"""Multientidad, fase 2: entidad por sesión y `SESSION_CONTEXT` en cada préstamo."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.pool import QueuePool

from app.core.api.middleware import TraceIdMiddleware
from app.core.config.settings import get_settings
from app.core.database import db, entidad
from app.core.database.entidad import Entidad
from app.core.security import auth
from app.integrations.workos_client import get_organizacion_id

UNA = [Entidad(1, "org_uno")]
DOS = [Entidad(1, "org_uno"), Entidad(2, "org_dos")]


class Conexion:
    """Conexión DBAPI falsa: guarda el valor de la entidad que se le escribe."""

    def __init__(self) -> None:
        self.valores: list[int | None] = []
        self.falla = False

    def cursor(self):
        def execute(sql, parametros=(None,)):
            if self.falla:
                raise RuntimeError("conexión rota")
            assert "sp_set_session_context" in sql and "read_only" not in sql
            self.valores.append(parametros[0])

        return SimpleNamespace(execute=execute, close=lambda: None)

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


@pytest.fixture
def registrar(monkeypatch):
    def instalar(filas):
        monkeypatch.setattr(entidad, "_leer_registro", lambda: list(filas))
        entidad.reiniciar_registro()

    return instalar


def _pool(creadas: list[Conexion]) -> QueuePool:
    def crear():
        creadas.append(Conexion())
        return creadas[-1]

    pool = QueuePool(cast(Any, crear), pool_size=1, max_overflow=0)
    entidad.instalar_contexto(pool)
    return pool


def test_la_conexion_reutilizada_no_conserva_la_entidad(registrar):
    registrar(DOS)
    creadas: list[Conexion] = []
    pool = _pool(creadas)
    for fila in (DOS[0], DOS[1], None):
        if fila is None:
            pool.connect().close()
        else:
            with entidad.en_entidad(fila):
                pool.connect().close()
    assert len(creadas) == 1
    # préstamo, devolución (limpia), ...
    assert creadas[0].valores == [1, None, 2, None, None, None]


def test_si_no_se_puede_limpiar_la_conexion_se_descarta(registrar):
    registrar(UNA)
    creadas: list[Conexion] = []
    pool = _pool(creadas)
    prestada = pool.connect()
    creadas[0].falla = True
    prestada.close()
    pool.connect().close()
    assert len(creadas) == 2


@pytest.mark.parametrize(
    "filas,esperado", [([], 1), (UNA, 1), ([Entidad(7)], 7), (DOS, None)]
)
def test_sin_sesion_solo_hay_valor_con_una_entidad(registrar, filas, esperado):
    registrar(filas)
    creadas: list[Conexion] = []
    prestada = _pool(creadas).connect()
    assert creadas[0].valores == [esperado]
    prestada.close()


def test_si_el_registro_falla_la_conexion_se_presta_sin_entidad(monkeypatch):
    def caido():
        raise OperationalError("x", {}, Exception("08001"))

    monkeypatch.setattr(entidad, "_leer_registro", caido)
    creadas: list[Conexion] = []
    prestada = _pool(creadas).connect()
    assert creadas[0].valores == [None]
    prestada.close()
    with pytest.raises(entidad.RegistroNoDisponible):
        entidad.resolver("org_uno")


def test_motores_de_la_aplicacion_tienen_el_contexto(monkeypatch):
    monkeypatch.setattr(
        type(get_settings()), "odbc_connection_string", lambda *_: "Driver={x}"
    )
    db.get_engine.cache_clear()
    try:
        for base in ("cooperativa", "seguridad"):
            motor = db.get_engine(base)
            assert event.contains(motor, "checkout", entidad._al_prestar)
            assert event.contains(motor, "checkin", entidad._al_devolver)
    finally:
        db.get_engine.cache_clear()


# --- Registro ------------------------------------------------------------------


@pytest.mark.parametrize(
    "filas,organizacion,esperado",
    [
        (UNA, "org_uno", UNA[0]),
        (DOS, "org_dos", DOS[1]),
    ],
)
def test_resolver(registrar, filas, organizacion, esperado):
    registrar(filas)
    assert entidad.resolver(organizacion) == esperado


@pytest.mark.parametrize(
    "filas,organizacion",
    [
        (UNA, "org_x"),  # ya no basta que sea la única activa
        (DOS, "org_x"),
        (DOS, None),
        ([*UNA, Entidad(2, "org_dos", False)], "org_dos"),
        ([Entidad(1, "org_uno", False)], "org_x"),
    ],
)
def test_resolver_rechaza(registrar, filas, organizacion):
    registrar(filas)
    with pytest.raises(entidad.OrganizacionNoRegistrada):
        entidad.resolver(organizacion)


def test_la_cache_vence_y_sobrevive_a_un_fallo(monkeypatch):
    reloj = [1000.0]
    filas: list[list[Entidad] | None] = [list(UNA)]

    def leer():
        if filas[0] is None:
            raise RuntimeError
        return filas[0]

    monkeypatch.setattr(entidad.time, "monotonic", lambda: reloj[0])
    monkeypatch.setattr(entidad, "_leer_registro", leer)
    assert entidad.registro() == UNA
    filas[0] = DOS
    assert entidad.registro() == UNA
    reloj[0] += entidad.TTL_REGISTRO + 1
    assert entidad.registro() == DOS
    filas[0] = None
    reloj[0] += entidad.TTL_REGISTRO + 1
    assert entidad.registro() == DOS


@pytest.mark.parametrize(
    "estado,vacio", [("42S02", True), ("42S22", True), ("28000", False)]
)
def test_solo_la_falta_de_migracion_cuenta_como_una_entidad(monkeypatch, estado, vacio):
    error = DBAPIError("SELECT", {}, Exception(estado, "detalle"))
    motor = SimpleNamespace(
        connect=lambda: (_ for _ in ()).throw(error), dispose=lambda: None
    )
    monkeypatch.undo()  # el lector real, no el de conftest
    monkeypatch.setattr(entidad, "create_engine", lambda *_a, **_k: motor)
    monkeypatch.setattr(
        type(get_settings()), "odbc_connection_string", lambda *_: "Driver={x}"
    )
    if vacio:
        assert entidad._leer_registro() == []
    else:
        with pytest.raises(DBAPIError):
            entidad._leer_registro()


# --- Sesión, hilos y tareas ------------------------------------------------------


@pytest.mark.parametrize("filas,organizacion", [(DOS, "org_x"), (DOS, None)])
def test_sesion_sin_entidad_responde_403(monkeypatch, registrar, filas, organizacion):
    registrar(filas)
    monkeypatch.setattr(get_settings(), "workos_organization_id", "")
    with pytest.raises(HTTPException) as error:
        auth._fijar_entidad(organizacion)
    assert error.value.status_code == 403


def test_sesion_sin_registro_disponible_responde_503(monkeypatch):
    def caido():
        raise RuntimeError

    monkeypatch.setattr(entidad, "_leer_registro", caido)
    with pytest.raises(HTTPException) as error:
        auth._fijar_entidad("org_uno")
    assert error.value.status_code == 503


def test_la_entidad_de_la_sesion_llega_a_los_hilos_del_endpoint(registrar):
    """Dependencia y endpoint síncronos corren en hilos distintos; dos peticiones a la
    vez no se mezclan y lo que manda el cliente no cuenta."""
    registrar(DOS)
    creadas: list[Conexion] = []

    def crear():
        creadas.append(Conexion())
        return creadas[-1]

    pool = QueuePool(cast(Any, crear), pool_size=2, max_overflow=0)
    entidad.instalar_contexto(pool)
    juntas = Barrier(2, timeout=10)

    def sesion(organizacion: str) -> None:
        # Hace de sesión validada: en producción la organización sale de WorkOS
        auth._fijar_entidad(organizacion)
        juntas.wait()

    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)

    @app.get("/{organizacion}", dependencies=[Depends(sesion)])
    def ver(organizacion: str, IdEntidad: int = 0):
        prestada = pool.connect()
        valor = cast(Any, prestada.dbapi_connection).valores[-1]
        juntas.wait()
        prestada.close()
        return valor

    with TestClient(app) as cliente, ThreadPoolExecutor(2) as hilos:
        uno, dos = hilos.map(
            lambda org: cliente.get(
                f"/{org}?IdEntidad=99", headers={"IdEntidad": "99"}
            ).json(),
            ["org_uno", "org_dos"],
        )
    assert (uno, dos) == (1, 2)


def test_ninguna_ruta_abre_la_conexion_antes_de_resolver_la_sesion():
    from app.main import app

    def llamadas(dependiente):
        for hija in dependiente.dependencies:
            yield from llamadas(hija)
            yield hija.call

    mal = []
    revisadas = 0
    for contexto in iter_route_contexts(app.routes):
        # La ruta con las dependencias de sus routers ya incluidas
        ruta = getattr(contexto, "_effective_route", contexto)
        dependiente = getattr(ruta, "dependant", None)
        if dependiente is None:
            continue
        orden = list(llamadas(dependiente))
        bases = [i for i, f in enumerate(orden) if f in (db.cooperativa, db.seguridad)]
        if bases and auth.usuario_actual in orden:
            revisadas += 1
            if min(bases) < orden.index(auth.usuario_actual):
                mal.append(f"{sorted(contexto.methods or [])} {contexto.path}")
    assert revisadas > 100
    assert mal == []


def test_recorrer_entidades(registrar):
    registrar([*DOS, Entidad(3, "org_tres", False)])
    creadas: list[Conexion] = []
    pool = _pool(creadas)

    def tarea(fila):
        pool.connect().close()
        return fila.id

    assert entidad.recorrer_entidades(tarea) == [1, 2]
    assert [v for v in creadas[0].valores if v is not None] == [1, 2]


class EnTransaccion:
    """Conexión de SQLAlchemy falsa, con la transacción abierta."""

    def __init__(self) -> None:
        self.valores: list[int] = []
        self.abierta = True
        self.descartada = False
        self.falla_con: int | None = None

    def in_transaction(self) -> bool:
        return self.abierta

    def exec_driver_sql(self, sql: str, parametros: tuple[int]) -> None:
        if parametros[0] == self.falla_con:
            raise OperationalError("", {}, Exception("conexión rota"))
        self.valores.append(parametros[0])

    def invalidate(self) -> None:
        self.descartada = True


def test_recorrer_en_transaccion_pasa_por_todas_y_vuelve(registrar):
    registrar([Entidad(3, "org_tres", False), *reversed(DOS)])
    conn = EnTransaccion()
    vistas: list[int] = []

    with entidad.en_entidad(DOS[1]):
        entidad.recorrer_en_transaccion(
            cast(Any, conn), lambda _: vistas.append(entidad.id_actual())
        )
        assert entidad.id_actual() == 2

    # Siempre en el mismo orden, también la inactiva, y la conexión vuelve a la suya
    assert vistas == [1, 2, 3]
    assert conn.valores == [1, 2, 3, 2]


def test_recorrer_en_transaccion_lee_el_registro_en_el_momento(registrar, monkeypatch):
    registrar(DOS)
    assert len(entidad.entidades_activas()) == 2
    monkeypatch.setattr(entidad, "_leer_registro", lambda: [*DOS, Entidad(3, "org_3")])
    conn = EnTransaccion()

    with entidad.en_entidad(DOS[0]):
        entidad.recorrer_en_transaccion(cast(Any, conn), lambda _: None)

    assert conn.valores == [1, 2, 3, 1]


def test_recorrer_en_transaccion_vuelve_a_la_suya_si_algo_falla(registrar):
    registrar(DOS)
    conn = EnTransaccion()

    def fallar(actual: Entidad) -> None:
        if actual.id == 2:
            raise ValueError

    with entidad.en_entidad(DOS[0]), pytest.raises(ValueError):
        entidad.recorrer_en_transaccion(cast(Any, conn), fallar)

    assert (conn.valores, conn.descartada) == ([1, 2, 1], False)


@pytest.mark.parametrize("fallar", [False, True])
def test_si_no_puede_volver_a_la_suya_la_conexion_se_descarta(registrar, fallar):
    registrar(DOS)
    conn = EnTransaccion()

    def tarea(actual: Entidad) -> None:
        if actual.id == 2:
            conn.falla_con = 1
            if fallar:
                raise ValueError

    # El error que se ve es el de la tarea, si lo hubo
    esperado = ValueError if fallar else OperationalError
    with entidad.en_entidad(DOS[0]), pytest.raises(esperado):
        entidad.recorrer_en_transaccion(cast(Any, conn), tarea)

    assert conn.descartada


def test_recorrer_en_transaccion_exige_transaccion_y_registro(registrar, monkeypatch):
    registrar(UNA)
    conn = EnTransaccion()
    conn.abierta = False
    with pytest.raises(RuntimeError):
        entidad.recorrer_en_transaccion(cast(Any, conn), lambda _: None)

    conn.abierta = True

    def fallar() -> list[Entidad]:
        raise OSError

    monkeypatch.setattr(entidad, "_leer_registro", fallar)
    with (
        entidad.en_entidad(UNA[0]),
        pytest.raises(entidad.RegistroNoDisponible),
    ):
        entidad.recorrer_en_transaccion(cast(Any, conn), lambda _: None)
    assert conn.valores == []


@pytest.mark.parametrize("organizacion,esperado", [("org_dos", 2), ("org_x", None)])
def test_la_sesion_validada_fija_la_entidad(
    monkeypatch, registrar, organizacion, esperado
):
    registrar(DOS)
    monkeypatch.setattr(get_settings(), "workos_organization_id", "")
    sesion = SimpleNamespace(
        user=SimpleNamespace(id="user_x", first_name="", last_name="", email="x@y.z"),
        session_id="session_x",
        organization_id=organizacion,
        roles=None,
        role=None,
        permissions=None,
    )
    if esperado is None:
        with pytest.raises(HTTPException) as error:
            auth._usuario(cast(Any, sesion))
        assert error.value.status_code == 403
        return
    auth._usuario(cast(Any, sesion))
    creadas: list[Conexion] = []
    prestada = _pool(creadas).connect()
    assert creadas[0].valores == [esperado]
    prestada.close()


# --- La organización de la sesión, exacta y activa ---------------------------------


@pytest.mark.parametrize(
    "filas,organizacion,esperada",
    [
        ([], "org_env", 1),
        ([], "org_otra", None),
        ([], None, None),
        ([Entidad(1)], "org_env", 1),
        ([Entidad(1)], "org_otra", None),
        ([Entidad(1, "org_uno")], "org_env", None),
        ([Entidad(1, activa=False)], "org_env", None),
        ([Entidad(1), Entidad(2, "org_dos", False)], "org_dos", None),
        ([Entidad(1), Entidad(2, "org_dos")], "org_dos", 2),
    ],
)
def test_resolver_exige_la_organizacion(
    monkeypatch, registrar, filas, organizacion, esperada
):
    registrar(filas)
    monkeypatch.setattr(get_settings(), "workos_organization_id", "org_env")
    if esperada is None:
        with pytest.raises(entidad.OrganizacionNoRegistrada):
            entidad.resolver(organizacion)
    else:
        assert entidad.resolver(organizacion).id == esperada


def test_la_organizacion_en_curso_es_la_de_la_entidad(monkeypatch):
    monkeypatch.setattr(get_settings(), "workos_organization_id", "org_env")
    assert get_organizacion_id() == "org_env"
    with entidad.en_entidad(Entidad(2, "org_dos")):
        assert get_organizacion_id() == "org_dos"
    with entidad.en_entidad(Entidad(2)), pytest.raises(RuntimeError):
        get_organizacion_id()
