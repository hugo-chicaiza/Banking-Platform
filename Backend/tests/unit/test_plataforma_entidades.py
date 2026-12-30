"""Administración de entidades, con dobles de SeguridadDB y de WorkOS."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, literal_column, text
from sqlalchemy.exc import DBAPIError
from workos.exceptions import BaseRequestException, NotFoundException

from app.core.config.settings import Settings, get_settings
from app.core.database import entidad as entidad_actual
from app.core.security import plataforma
from app.main import app
from app.modules.plataforma import repository, service
from tests.sesion import simular_sesion, usuario_con_roles

URL = "/api/v1/plataforma/entidades"
RUC = "1790000000001"
ALTA = {"nombre": "Cooperativa Nueva", "ruc": RUC}


class Base:
    """`repository` en memoria; la fila 1 es la cooperativa actual."""

    def __init__(self) -> None:
        self.filas = {1: self._fila(1, None, None, "A", "org_actual")}

    def _fila(self, id_, nombre, ruc, estado, org=None):
        return {
            "IdEntidad": id_,
            "Nombre": nombre,
            "RUC": ruc,
            "Estado": estado,
            "IdOrganizacionWorkOS": org,
            "Referencia": f"ref-{id_}",
        }

    def listar(self, _conn):
        return [dict(f) for f in self.filas.values()]

    def obtener(self, _conn, id_, *, bloquear=False):
        return dict(self.filas[id_]) if id_ in self.filas else None

    def ruc_en_uso(self, _conn, ruc, salvo=None):
        return any(f["RUC"] == ruc and i != salvo for i, f in self.filas.items())

    def insertar(self, _conn, nombre, ruc):
        id_ = max(self.filas) + 1
        self.filas[id_] = self._fila(id_, nombre, ruc, "I")
        return id_

    def actualizar(self, _conn, id_, nombre, ruc, estado):
        self.filas[id_].update(Nombre=nombre, RUC=ruc, Estado=estado)

    def vincular_organizacion(self, _conn, id_, org):
        if self.filas[id_]["IdOrganizacionWorkOS"] is not None:
            return False
        self.filas[id_]["IdOrganizacionWorkOS"] = org
        return True


class WorkOS:
    def __init__(self) -> None:
        self.creadas: dict[str, str] = {}
        self.caido = False
        self.nombres: list[str] = []

    def get_organization_by_external_id(self, referencia):
        if self.caido:
            raise BaseRequestException(MagicMock(), None)
        if referencia not in self.creadas:
            raise NotFoundException(MagicMock(), None)
        return SimpleNamespace(id=self.creadas[referencia])

    def create_organization(self, *, name, external_id):
        self.nombres.append(name)
        self.creadas[external_id] = f"org_{len(self.creadas) + 1}"
        return SimpleNamespace(id=self.creadas[external_id])


@pytest.fixture
def base(monkeypatch):
    base = Base()
    for nombre in (
        "listar",
        "obtener",
        "ruc_en_uso",
        "insertar",
        "actualizar",
        "vincular_organizacion",
    ):
        monkeypatch.setattr(repository, nombre, getattr(base, nombre))

    @contextmanager
    def transaccion():
        yield MagicMock()

    monkeypatch.setattr(service, "_transaccion", transaccion)
    monkeypatch.setattr(
        service, "registrar_en_transaccion", lambda _c, e: eventos.append(e)
    )
    return base


eventos: list = []


@pytest.fixture(autouse=True)
def _sin_eventos_previos():
    eventos.clear()


@pytest.fixture
def workos(monkeypatch):
    falso = WorkOS()
    monkeypatch.setattr(
        service, "get_workos", lambda: SimpleNamespace(organizations=falso)
    )
    return falso


@pytest.fixture
def cliente():
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def concedido(monkeypatch):
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)


@pytest.mark.parametrize("editor", [False, True])
def test_el_rol_admin_no_basta(cliente, base, workos, monkeypatch, editor):
    monkeypatch.setattr(get_settings(), "editor_funciones_activo", editor)
    if editor:
        from app.modules.seguridad import funciones

        monkeypatch.setattr(funciones, "autorizar_operacion", lambda *_: False)
    for metodo, url in (
        ("get", URL),
        ("post", URL),
        ("patch", f"{URL}/1"),
        ("post", f"{URL}/2/organizacion"),
    ):
        respuesta = cliente.request(metodo, url, json=ALTA)
        assert respuesta.status_code == 403, (metodo, url, respuesta.text)
    assert list(base.filas) == [1]


def _motor_que_falla(sqlstate):
    motor = MagicMock()
    motor.connect.side_effect = DBAPIError("SELECT", {}, Exception(sqlstate, "x"))
    return lambda _db: motor


_CONSULTAR_REAL = plataforma._consultar


@pytest.mark.parametrize("sqlstate,codigo", [("42S02", 403), ("08001", 503)])
def test_sin_migrar_niega_y_sin_base_no_concede(cliente, monkeypatch, sqlstate, codigo):
    monkeypatch.setattr(plataforma, "_consultar", _CONSULTAR_REAL)
    monkeypatch.setattr(plataforma, "get_engine", _motor_que_falla(sqlstate))
    assert cliente.get(URL).status_code == codigo
    assert plataforma.es_administrador(usuario_con_roles("ADMIN")) is False


def test_sin_usuario_interno_no_es_administrador(concedido):
    usuario = replace(usuario_con_roles("ADMIN"), id_interno=None)
    assert plataforma.es_administrador(usuario) is False


def test_alta_queda_inactiva_con_organizacion_y_bitacora(
    cliente, base, workos, concedido
):
    respuesta = cliente.post(URL, json=ALTA)
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json() == {
        "idEntidad": 2,
        "nombre": "Cooperativa Nueva",
        "ruc": RUC,
        "estado": "I",
        "organizacionPendiente": False,
    }
    assert workos.creadas == {"ref-2": "org_1"}
    assert [e.accion for e in eventos] == [
        "PLATAFORMA_ENTIDAD_REGISTRADA",
        "PLATAFORMA_ORGANIZACION_CREADA",
    ]
    assert cliente.post(URL, json=ALTA).json()["code"] == "RUC_DUPLICADO"
    assert len(cliente.get(URL).json()) == 2


def test_workos_caido_deja_pendiente_y_el_reintento_no_duplica(
    cliente, base, workos, concedido, eventos_auditados
):
    workos.caido = True
    respuesta = cliente.post(URL, json=ALTA)
    assert respuesta.status_code == 201
    assert respuesta.json()["organizacionPendiente"] is True
    assert eventos_auditados[-1].resultado == "Fallido"
    reintento = cliente.post(f"{URL}/2/organizacion")
    assert reintento.status_code == 503
    assert reintento.json()["code"] == "ORGANIZACION_PENDIENTE"

    workos.caido = False
    for _ in range(2):
        respuesta = cliente.post(f"{URL}/2/organizacion")
        assert respuesta.json()["organizacionPendiente"] is False
    assert workos.creadas == {"ref-2": "org_1"}


def test_el_reintento_usa_el_nombre_corregido(cliente, base, workos, concedido):
    workos.caido = True
    cliente.post(URL, json=ALTA)
    cliente.patch(f"{URL}/2", json={"nombre": "Nombre corregido"})
    workos.caido = False
    cliente.post(f"{URL}/2/organizacion")
    assert workos.nombres == ["Nombre corregido"]


def test_fallo_al_vincular_se_recupera_la_misma_organizacion(
    cliente, base, workos, concedido, monkeypatch
):
    def caer(*_):
        raise RuntimeError("sin base")

    monkeypatch.setattr(repository, "vincular_organizacion", caer)
    assert cliente.post(URL, json=ALTA).json()["organizacionPendiente"] is True
    monkeypatch.setattr(repository, "vincular_organizacion", base.vincular_organizacion)
    cliente.post(f"{URL}/2/organizacion")
    assert base.filas[2]["IdOrganizacionWorkOS"] == "org_1"
    assert len(workos.creadas) == 1


def test_estados_que_el_servidor_rechaza(cliente, base, workos, concedido):
    cliente.post(URL, json=ALTA)
    activar = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert activar.json()["code"] == "ACTIVACION_NO_DISPONIBLE"
    desactivar = cliente.patch(f"{URL}/1", json={"estado": "I"})
    assert desactivar.json()["code"] == "ENTIDAD_PRINCIPAL"
    assert cliente.post(f"{URL}/1/organizacion").json()["code"] == "ENTIDAD_PRINCIPAL"
    assert base.filas[1]["Estado"] == "A" and base.filas[2]["Estado"] == "I"


def test_edicion(cliente, base, workos, concedido):
    cliente.post(URL, json=ALTA)
    respuesta = cliente.patch(f"{URL}/1", json={"nombre": " Cooperativa "})
    assert respuesta.json()["nombre"] == "Cooperativa"
    assert eventos[-1].accion == "PLATAFORMA_ENTIDAD_EDITADA"
    assert cliente.patch(f"{URL}/1", json={"ruc": RUC}).json()["code"] == (
        "RUC_DUPLICADO"
    )
    assert cliente.patch(f"{URL}/9", json={"nombre": "x"}).status_code == 404


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"nombre": "x", "ruc": "1790000000002"},
        {"nombre": "x", "ruc": "9990000000001"},
        {"nombre": " ", "ruc": RUC},
        ALTA | {"estado": "A"},
        ALTA | {"idEntidad": 7},
    ],
)
def test_entradas_no_validas(cliente, base, workos, concedido, cuerpo):
    assert cliente.post(URL, json=cuerpo).status_code == 400
    assert list(base.filas) == [1]


def test_la_concesion_no_trae_ids_ni_correos():
    guion = (
        Path(__file__).resolve().parents[2]
        / "scripts/sql/multientidad/conceder_administrador_plataforma.sql"
    ).read_text(encoding="ascii")
    assert "$(UsuarioID)" in guion and "@" + "enquo" not in guion


@pytest.mark.parametrize(
    "guion,evento",
    [
        ("conceder_administrador_plataforma.sql", "PLATAFORMA_ADMIN_CONCEDIDO"),
        ("retirar_administrador_plataforma.sql", "PLATAFORMA_ADMIN_RETIRADO"),
    ],
)
def test_concesion_y_retirada_confirman_base_y_quedan_en_bitacora(guion, evento):
    backend = Path(__file__).resolve().parents[2]
    sql = (backend / "scripts/sql/multientidad" / guion).read_text(encoding="ascii")
    migracion = backend / "migrations/seguridad"
    sembrados = (migracion / "202612251000_plataforma_entidades.up.sql").read_text()
    assert "DB_NAME() <> N'$(BaseDestino)'" in sql and "ORIGINAL_LOGIN()" in sql
    assert f"@CodigoEvento = '{evento}'" in sql and f"('{evento}'," in sembrados


# --- Activación de una cooperativa adicional ----------------------------------------

APTA = {
    "Motor": 3,
    "Base": "Coop_desechable",
    "Marca": "1",
    "Exento": 0,
    "Propias": 9,
    "SinAislar": 0,
}


def _ajustes(**cambios):
    valores = {
        "app_env": "development",
        "activacion_entidades_habilitada": True,
        "cooperativa_db_server": "localhost",
        "seguridad_db_server": "127.0.0.1",
        "cooperativa_db_name": "Coop_desechable",
        "seguridad_db_name": "Seg_desechable",
    }
    return Settings(_env_file=None, **(valores | cambios))  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(
    "cambios",
    [
        {"activacion_entidades_habilitada": False},
        {"cooperativa_db_server": "x.database.windows.net"},
        {"seguridad_db_server": "x.database.windows.net"},
        {"cooperativa_db_name": "CooperativaDB"},
        {"seguridad_db_name": "SeguridadDB"},
    ],
)
def test_la_activacion_exige_ajuste_y_bases_locales_desechables(cambios):
    assert _ajustes().permite_activar_entidades is True
    assert _ajustes(**cambios).permite_activar_entidades is False


_DEV = "x.database.windows.net"


def test_un_servidor_de_desarrollo_nombrado_tambien_permite_activar():
    compartidos = {
        "cooperativa_db_server": _DEV,
        "seguridad_db_server": _DEV,
        "cooperativa_db_name": "CooperativaDB",
        "seguridad_db_name": "SeguridadDB",
    }
    assert _ajustes(**compartidos).permite_activar_entidades is False
    nombrado = compartidos | {
        "activacion_entidades_servidores_dev": f" {_DEV.upper()} "
    }
    assert _ajustes(**nombrado).permite_activar_entidades is True
    for cambios in (
        {"seguridad_db_server": "otro.database.windows.net"},
        {"activacion_entidades_habilitada": False},
    ):
        assert _ajustes(**(nombrado | cambios)).permite_activar_entidades is False


@pytest.mark.parametrize("entorno", ["production", "staging"])
def test_el_ajuste_impide_arrancar_fuera_de_development(entorno):
    with pytest.raises(ValidationError, match="solo se permite en development"):
        _ajustes(app_env=entorno)
    assert Settings.model_fields["activacion_entidades_habilitada"].default is False


@pytest.fixture
def activable(monkeypatch, cliente, base, workos, concedido, eventos_auditados):
    """Entidad 2 registrada con todo lo que la activación pide; cada prueba lo daña."""
    cliente.post(URL, json=ALTA)
    estado = SimpleNamespace(
        matriz="001",
        admin=[7, 8],
        cooperativa=dict(APTA),
        seguridad=dict(APTA),
        accesos={"Funciones": 4, "Pestanas": 2},
        leidas=[],
        sin_vinculo=[],
        invitados=set(),
    )
    plantilla = {"Funciones": 4, "Pestanas": 2}

    @contextmanager
    def conexion(nombre):
        estado.leidas.append(entidad_actual.actual())
        yield nombre

    def matriz(_conn):
        return estado.matriz

    def admin(_conn, *, habilitado=False, vinculados=()):
        assert habilitado
        return estado.admin

    monkeypatch.setattr(service, "get_settings", _ajustes)
    monkeypatch.setattr(
        service, "_conexion_entidad_cooperativa", lambda: conexion("cooperativa")
    )
    monkeypatch.setattr(
        service, "_transaccion_entidad_seguridad", lambda: conexion("seguridad")
    )
    monkeypatch.setattr(repository, "matriz_activa", matriz)
    monkeypatch.setattr(repository, "administradores", admin)
    monkeypatch.setattr(
        repository, "administradores_sin_vinculo", lambda _c: estado.sin_vinculo
    )
    monkeypatch.setattr(service, "_puede_entrar", lambda e: e in estado.invitados)
    monkeypatch.setattr(repository, "aislamiento", lambda c: getattr(estado, c))
    monkeypatch.setattr(
        repository,
        "accesos_por_rol",
        lambda _c: estado.accesos if entidad_actual.id_actual() == 2 else plantilla,
    )
    return estado


def test_activa_la_segunda_cooperativa_completa(cliente, base, activable):
    respuesta = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert respuesta.status_code == 200, respuesta.text
    assert base.filas[2]["Estado"] == "A"
    # Todo se lee en la entidad destino, salvo la referencia de la plantilla
    assert [e.id for e in activable.leidas] == [2, 2, 1]
    assert eventos[-1].accion == "PLATAFORMA_ENTIDAD_EDITADA"
    # Repetir no vuelve a comprobar
    activable.matriz = None
    assert cliente.patch(f"{URL}/2", json={"estado": "A"}).status_code == 200


@pytest.mark.parametrize(
    "dano,falta",
    [
        ({"matriz": None}, "sembrar"),
        ({"admin": []}, "dos administradores"),
        ({"admin": [7]}, "dos administradores"),
        ({"cooperativa": APTA | {"Motor": 5}}, "Azure"),
        ({"seguridad": APTA | {"Motor": 8}}, "Azure"),
        ({"seguridad": APTA | {"Motor": None}}, "Azure"),
        ({"accesos": {"Funciones": 4, "Pestanas": 0}}, "sembrar"),
        ({"accesos": {"Funciones": 0, "Pestanas": 2}}, "sembrar"),
        ({"cooperativa": APTA | {"Marca": None}}, "desechables"),
        ({"seguridad": APTA | {"Base": "SeguridadDB"}}, "desechables"),
        ({"cooperativa": APTA | {"SinAislar": 1}}, "aislamiento"),
        ({"seguridad": APTA | {"Propias": 0}}, "aislamiento"),
        ({"seguridad": APTA | {"Exento": 1}}, "aislamiento"),
    ],
)
def test_cada_comprobacion_previa_impide_activar(
    cliente, base, activable, eventos_auditados, dano, falta
):
    vars(activable).update(dano)
    respuesta = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "ACTIVACION_INCOMPLETA"
    assert falta in respuesta.json()["detail"]
    assert base.filas[2]["Estado"] == "I"
    assert eventos_auditados[-1].resultado == "Fallido"


def test_un_administrador_nunca_invitado_no_cuenta_para_activar(
    cliente, base, activable
):
    activable.sin_vinculo = [(8, "segunda", "segunda@ejemplo.invalid")]

    rechazada = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert rechazada.json()["code"] == "ACTIVACION_INCOMPLETA"
    assert "dos administradores" in rechazada.json()["detail"]

    activable.invitados.add("segunda@ejemplo.invalid")
    assert cliente.patch(f"{URL}/2", json={"estado": "A"}).status_code == 200


def test_sin_organizacion_no_se_activa(cliente, base, activable):
    base.filas[2]["IdOrganizacionWorkOS"] = None
    respuesta = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert "WorkOS" in respuesta.json()["detail"]
    assert base.filas[2]["Estado"] == "I"


def test_sin_poder_comprobar_no_se_activa(cliente, base, activable, monkeypatch):
    def caer(_conn):
        raise DBAPIError("SELECT", {}, Exception())

    monkeypatch.setattr(repository, "aislamiento", caer)
    respuesta = cliente.patch(f"{URL}/2", json={"estado": "A"})
    assert respuesta.status_code == 503
    assert base.filas[2]["Estado"] == "I"


@pytest.mark.parametrize(
    "estado,entra", [("Invitado", True), ("Activo", True), ("Bloqueado", False)]
)
def test_solo_cuenta_un_administrador_que_pueda_entrar(monkeypatch, estado, entra):
    monkeypatch.setattr(repository, "_EN_CURSO", literal_column("2"))
    motor = create_engine("sqlite://")
    with motor.begin() as conn:
        conn.exec_driver_sql("ATTACH ':memory:' AS Organizacion")
        conn.exec_driver_sql(
            "CREATE TABLE Organizacion.Usuarios (UsuarioID, KeyUsuario, RolesWorkOS, "
            "Estado, IdEntidad)"
        )
        conn.execute(
            text("INSERT INTO Organizacion.Usuarios VALUES (7, NULL, 'ADMIN', :e, 2)"),
            {"e": estado},
        )
        assert repository.administradores(conn) == [7]
        habilitado = repository.administradores(conn, habilitado=True)
        assert habilitado == ([7] if entra else [])
        conn.exec_driver_sql("ALTER TABLE Organizacion.Usuarios ADD NombreUsuario")
        conn.exec_driver_sql("ALTER TABLE Organizacion.Usuarios ADD Email")
        conn.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET NombreUsuario='a', Email='a@x.invalid'"
        )
        assert repository.administradores_sin_vinculo(conn) == (
            [(7, "a", "a@x.invalid")] if entra else []
        )
    motor.dispose()


def test_comprueba_y_activa_con_la_fila_bloqueada(
    cliente, base, activable, monkeypatch
):
    pasos = []

    @contextmanager
    def transaccion():
        pasos.append("abre")
        yield MagicMock()
        pasos.append("cierra")

    def obtener(conn, id_, *, bloquear=False):
        if bloquear:
            pasos.append("bloquea")
        return base.obtener(conn, id_)

    def aislamiento(nombre):
        pasos.append("comprueba")
        return getattr(activable, nombre)

    def actualizar(*args, **campos):
        pasos.append("actualiza")
        base.actualizar(*args, **campos)

    monkeypatch.setattr(service, "_transaccion", transaccion)
    monkeypatch.setattr(repository, "obtener", obtener)
    monkeypatch.setattr(repository, "aislamiento", aislamiento)
    monkeypatch.setattr(repository, "actualizar", actualizar)

    assert cliente.patch(f"{URL}/2", json={"estado": "A"}).status_code == 200
    assert pasos == [
        "abre",
        "bloquea",
        "comprueba",
        "comprueba",
        "actualiza",
        "cierra",
    ]
