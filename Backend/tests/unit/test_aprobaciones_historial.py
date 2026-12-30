"""Pruebas unitarias de historial, antigüedad, indicadores y reporte APR-01 (E8-07)."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import lecturas, router
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.servicio import Servicio
from app.modules.reportes import aprobaciones as rep_aprobaciones
from app.modules.reportes import definicion
from app.modules.reportes import repository as rep_repo
from tests.sesion import simular_sesion, usuario_con_roles

BASE_HISTORIAL = "/api/v1/aprobaciones/historial/busqueda"
BASE_INDICADORES = "/api/v1/aprobaciones/indicadores"


class _FakeRow(dict):
    def __getattr__(self, nombre: str) -> Any:
        try:
            return self[nombre]
        except KeyError as exc:
            raise AttributeError(nombre) from exc


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = [_FakeRow(r) for r in rows]

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[_FakeRow]:
        return list(self._rows)

    def first(self) -> _FakeRow | None:
        return self._rows[0] if self._rows else None

    def scalar(self) -> Any:
        if not self._rows:
            return None
        return next(iter(self._rows[0].values()))


class _FakeConn:
    def __init__(self, filas: list[dict[str, Any]], *, dias_alerta: int = 3) -> None:
        self._filas = filas
        self._dias_alerta = dias_alerta
        self.ultima_consulta: str = ""
        self.ultimos_params: dict[str, Any] = {}

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        self.ultima_consulta = sql
        self.ultimos_params = dict(params or {})
        if "FROM Parametros.Parametro " in sql:
            return _FakeResult(
                [
                    {
                        "IdParametro": 99,
                        "Clave": "APR_DIAS_RESALTAR",
                        "Modulo": "Aprobaciones",
                        "TipoDato": "Entero",
                        "Estado": "A",
                        "ValorMinimo": 1,
                        "ValorMaximo": None,
                        "ValoresPermitidos": None,
                    }
                ]
            )
        if "FROM Parametros.ParametroValor" in sql:
            return _FakeResult([{"Valor": str(self._dias_alerta)}])
        if "FROM Reportes.Definicion" in sql and "WHERE Codigo = :codigo" in sql:
            return _FakeResult(
                [
                    {
                        "Codigo": "APR-01",
                        "Nombre": "Historial y antigüedad de aprobaciones",
                        "Modulo": "aprobaciones",
                        "Roles": "ADMIN,SUPERVISOR,AUDITOR",
                        "RangoMaximoDias": 366,
                        "FilasMaximas": 50000,
                        "Formatos": "CSV,PDF",
                        "Estado": "A",
                    }
                ]
            )
        if "FROM Seguridad.SolicitudAprobacionEvento WHERE IdSolicitud" in sql:
            return _FakeResult([])
        if "FROM Seguridad.SolicitudAprobacion" in sql:
            filtradas = _filtrar_filas(self._filas, self.ultimos_params)
            if "COUNT(*) OVER()" in sql:
                total = len(filtradas)
                offset = int(self.ultimos_params.get("offset", 0))
                limite = int(self.ultimos_params.get("limite", 20))
                pagina = filtradas[offset : offset + limite]
                return _FakeResult([{**f, "TotalFiltrado": total} for f in pagina])
            return _FakeResult(filtradas)
        return _FakeResult([])

    def rollback(self) -> None:
        pass


class _FakeEngine:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    @contextmanager
    def connect(self) -> Iterator[_FakeConn]:
        yield self._conn


def _filtrar_filas(
    filas: list[dict[str, Any]], params: dict[str, Any]
) -> list[dict[str, Any]]:
    org = params.get("org")
    es_global = params.get("global", 1)
    agencias = set(params.get("agencias") or ())
    agencia = params.get("agencia")
    utc_desde = params.get("utc_desde")
    utc_hasta = params.get("utc_hasta")
    estado = params.get("estado")
    operacion = params.get("operacion")
    solicitante = params.get("solicitante")
    aprobador = params.get("aprobador")

    resultado: list[dict[str, Any]] = []
    for f in filas:
        if org and f["IdOrganizacion"] != org:
            continue
        if (
            not es_global
            and f["IdAgencia"] is not None
            and f["IdAgencia"] not in agencias
        ):
            continue
        if agencia is not None and f["IdAgencia"] != agencia:
            continue
        fecha_sol = f["FechaSolicitud"].replace(tzinfo=None)
        if utc_desde is not None and fecha_sol < utc_desde:
            continue
        if utc_hasta is not None and fecha_sol >= utc_hasta:
            continue
        if estado is not None and f["Estado"] != estado:
            continue
        if operacion is not None and f["CodigoTransaccion"] != operacion:
            continue
        if solicitante is not None and f["IdInternoSolicitante"] != solicitante:
            continue
        if aprobador is not None and f["IdInternoResolutor"] != aprobador:
            continue
        resultado.append(f)
    return resultado


def _solicitud(
    id_solicitud: int,
    *,
    codigo: str = "APR_PARAMETRO",
    estado: str = "Pendiente",
    agencia: str | None = "001",
    fecha_solicitud: datetime,
    fecha_resolucion: datetime | None = None,
    solicitante_id: int = 10,
    resolutor_id: int | None = None,
    codigo_error: str | None = None,
    por_relevo: int = 0,
) -> dict[str, Any]:
    return {
        "IdSolicitud": id_solicitud,
        "IdOrganizacion": "org_1",
        "CodigoTransaccion": codigo,
        "TipoObjetivo": "Parametro",
        "IdObjetivo": f"OBJ-{id_solicitud}",
        "IdAgencia": agencia,
        "Estado": estado,
        "FechaSolicitud": fecha_solicitud,
        "SolicitadoPor": f"user_{solicitante_id}",
        "NombreSolicitante": f"Solicitante {solicitante_id}",
        "IdInternoSolicitante": solicitante_id,
        "ResueltoPor": f"user_{resolutor_id}" if resolutor_id else None,
        "NombreResolutor": f"Aprobador {resolutor_id}" if resolutor_id else None,
        "IdInternoResolutor": resolutor_id,
        "FechaResolucion": fecha_resolucion,
        "Comentario": None,
        "CodigoError": codigo_error,
        "PorRelevo": por_relevo,
    }


@pytest.fixture
def http() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def _instalar_actor(
    roles: tuple[str, ...],
    agencias: tuple[str, ...] = ("001",),
    *,
    filas: list[dict[str, Any]] | None = None,
    dias_alerta: int = 3,
) -> _FakeConn:
    usuario = replace(
        usuario_con_roles(*roles),
        id_organizacion="org_1",
        id_agencia=agencias[0] if agencias else None,
        id_agencias=agencias,
        id_interno=1,
    )
    simular_sesion(app, usuario)
    actor = Actor(
        sujeto=usuario.id_usuario,
        organizacion="org_1",
        nombre=usuario.nombre,
        id_interno=1,
        roles=roles,
        permisos=frozenset(usuario.permisos),
        agencias=agencias,
    )
    conn = _FakeConn(filas or [], dias_alerta=dias_alerta)
    servicio = Servicio(_FakeEngine(conn), _FakeEngine(conn), registro_inicial())  # type: ignore[arg-type]
    app.dependency_overrides[router.actual] = lambda: actor
    app.dependency_overrides[router.servicio] = lambda: servicio
    return conn


def test_las_notificaciones_no_quedan_en_cache(
    http: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _instalar_actor(("ADMIN",))
    monkeypatch.setattr(lecturas, "notificaciones", lambda *_a, **_k: {"items": []})
    respuesta = http.get("/api/v1/aprobaciones/notificaciones")
    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store"


def test_criterio1_pendiente_antigua_resaltada_con_edad_y_auditoria(
    http: TestClient, monkeypatch: pytest.MonkeyPatch, eventos_auditados: list[Any]
) -> None:
    ahora = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    monkeypatch.setattr(
        lecturas,
        "datetime",
        type(
            "_DT",
            (datetime,),
            {
                "now": classmethod(
                    lambda cls, tz=None: ahora if tz else ahora.replace(tzinfo=None)
                ),
            },
        ),
    )
    filas = [
        _solicitud(
            1,
            estado="Pendiente",
            fecha_solicitud=ahora - timedelta(days=5),
        ),
        _solicitud(
            2,
            estado="Pendiente",
            fecha_solicitud=ahora - timedelta(days=2),
        ),
        _solicitud(
            3,
            estado="Ejecutada",
            fecha_solicitud=ahora - timedelta(days=6),
            fecha_resolucion=ahora - timedelta(days=4),
            resolutor_id=20,
        ),
    ]
    _instalar_actor(("AUDITOR",), ("001",), filas=filas, dias_alerta=3)

    r = http.post(
        BASE_HISTORIAL,
        json={"desde": "2026-11-01", "hasta": "2026-12-03"},
    )

    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    datos = r.json()
    assert datos["total"] == 3
    assert datos["diasAlerta"] == 3
    por_id = {item["idSolicitud"]: item for item in datos["items"]}
    assert por_id[1]["vencida"] is True
    assert por_id[1]["antiguedadDias"] == 5
    assert por_id[2]["vencida"] is False
    assert por_id[2]["antiguedadDias"] == 2
    assert por_id[3]["vencida"] is False
    assert por_id[3]["resultadoEjecucion"] == "Exitoso"
    assert eventos_auditados[-1].accion == "APR_HISTORIAL_CONSULTA"


def test_criterio2_indicadores_igual_total_historial_y_metricas(
    http: TestClient, eventos_auditados: list[Any]
) -> None:
    base = datetime(2026, 11, 10, 15, 0, tzinfo=UTC)
    filas = [
        _solicitud(
            1,
            codigo="OP_A",
            estado="Ejecutada",
            fecha_solicitud=base,
            fecha_resolucion=base + timedelta(hours=2),
            resolutor_id=20,
            por_relevo=1,
        ),
        _solicitud(
            2,
            codigo="OP_A",
            estado="Rechazada",
            fecha_solicitud=base + timedelta(days=1),
            fecha_resolucion=base + timedelta(days=1, hours=4),
            resolutor_id=21,
        ),
        _solicitud(
            3,
            codigo="OP_B",
            estado="Pendiente",
            fecha_solicitud=base + timedelta(days=2),
        ),
        _solicitud(
            4,
            codigo="OP_B",
            estado="Ejecutada",
            fecha_solicitud=base + timedelta(days=3),
            fecha_resolucion=base + timedelta(days=3, hours=6),
            resolutor_id=20,
        ),
    ]
    _instalar_actor(("ADMIN",), ("001",), filas=filas)

    r_hist = http.post(
        BASE_HISTORIAL,
        json={"desde": "2026-11-01", "hasta": "2026-11-30"},
    )
    r_ind = http.post(
        BASE_INDICADORES,
        json={"anio": 2026, "mes": 11},
    )

    assert r_hist.status_code == 200
    assert r_ind.status_code == 200
    assert r_ind.headers["cache-control"] == "no-store"
    ind = r_ind.json()
    assert ind["total"] == r_hist.json()["total"] == 4
    assert ind["porcentajeAprobadas"] == 50.0
    assert ind["porcentajeRechazadas"] == 25.0
    assert ind["medianaResolucionHoras"] == 4.0
    assert ind["resueltasPorRelevo"] == 1
    assert len(ind["porOperacion"]) == 2
    assert eventos_auditados[-1].accion == "APR_HISTORIAL_CONSULTA"


@pytest.mark.parametrize("rol", ["CAJERO", "ASESOR", "CONTADOR", "APROBADOR_CREDITO"])
@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        (BASE_HISTORIAL, {"desde": "2026-11-01", "hasta": "2026-11-30"}),
        (BASE_INDICADORES, {"anio": 2026, "mes": 11}),
    ],
)
def test_roles_no_autorizados_reciben_403(
    http: TestClient, rol: str, ruta: str, cuerpo: dict[str, Any]
) -> None:
    _instalar_actor((rol,))

    r = http.post(ruta, json=cuerpo)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        (BASE_HISTORIAL, {"desde": "2026-11-01", "hasta": "2026-11-30"}),
        (BASE_INDICADORES, {"anio": 2026, "mes": 11}),
    ],
)
def test_filtros_no_aceptados_en_query_string(
    http: TestClient, ruta: str, cuerpo: dict[str, Any]
) -> None:
    _instalar_actor(("AUDITOR",))

    r = http.post(f"{ruta}?solicitante=10", json=cuerpo)

    assert r.status_code == 400
    assert r.json()["code"] == "FILTROS_EN_URL"


def test_auditor_puede_abrir_detalle_solicitud_existente(
    http: TestClient, monkeypatch: pytest.MonkeyPatch, eventos_auditados: list[Any]
) -> None:
    from app.modules.aprobaciones.congelacion import congelar

    ahora = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    congelado = congelar(
        {
            "cambio": {"valor": "5"},
            "antes": {"valor": "3"},
            "despues": {"valor": "5"},
            "version": "1",
        }
    )
    fila = {
        **_solicitud(15, estado="Pendiente", fecha_solicitud=ahora - timedelta(days=4)),
        "Contenido": congelado.texto,
        "HashContenido": congelado.huella,
    }
    _instalar_actor(("AUDITOR",), ("001",), filas=[fila])
    monkeypatch.setattr(lecturas, "obtener", lambda _seg, _id, _org: fila)

    r = http.get("/api/v1/aprobaciones/15")

    assert r.status_code == 200
    assert r.json()["antes"] == {"valor": "3"}
    assert r.json()["despues"] == {"valor": "5"}
    assert eventos_auditados[-1].accion == "APR_HISTORIAL_CONSULTA"
    assert eventos_auditados[-1].id_registro == "15"
    assert eventos_auditados[-1].cambios is None


def test_cajero_no_puede_abrir_detalle_ajeno_recibe_404(
    http: TestClient, monkeypatch: pytest.MonkeyPatch, eventos_auditados: list[Any]
) -> None:
    from app.modules.aprobaciones.congelacion import congelar

    ahora = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    congelado = congelar(
        {
            "cambio": {"valor": "5"},
            "antes": {"valor": "3"},
            "despues": {"valor": "5"},
            "version": "1",
        }
    )
    fila = {
        **_solicitud(16, estado="Pendiente", fecha_solicitud=ahora - timedelta(days=1)),
        "Contenido": congelado.texto,
        "HashContenido": congelado.huella,
    }
    _instalar_actor(("CAJERO",), ("001",), filas=[fila])
    monkeypatch.setattr(lecturas, "obtener", lambda _seg, _id, _org: fila)
    previos = len(eventos_auditados)

    r = http.get("/api/v1/aprobaciones/16")

    assert r.status_code == 404
    assert r.json()["code"] == "SOLICITUD_NO_ENCONTRADA"
    assert len(eventos_auditados) == previos


def test_criterio3_pendientes_sin_rango_lista_todas_las_antiguedades(
    http: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ahora = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    monkeypatch.setattr(
        lecturas,
        "datetime",
        type(
            "_DT",
            (datetime,),
            {
                "now": classmethod(
                    lambda cls, tz=None: ahora if tz else ahora.replace(tzinfo=None)
                ),
            },
        ),
    )
    filas = [
        _solicitud(
            1,
            estado="Pendiente",
            fecha_solicitud=ahora - timedelta(days=500),
        ),
        _solicitud(
            2,
            estado="Pendiente",
            fecha_solicitud=ahora - timedelta(days=2),
        ),
        _solicitud(
            3,
            estado="Ejecutada",
            fecha_solicitud=ahora - timedelta(days=500),
            fecha_resolucion=ahora - timedelta(days=499),
            resolutor_id=20,
        ),
    ]
    _instalar_actor(("AUDITOR",), ("001",), filas=filas, dias_alerta=3)

    r = http.post(BASE_HISTORIAL, json={"estado": "Pendiente"})

    assert r.status_code == 200
    datos = r.json()
    assert datos["total"] == 2
    assert {item["idSolicitud"] for item in datos["items"]} == {1, 2}


@pytest.mark.parametrize(
    ("cuerpo", "status", "code"),
    [
        ({}, 400, "RANGO_REQUERIDO"),
        ({"estado": "Ejecutada"}, 400, "RANGO_REQUERIDO"),
        ({"estado": "Pendiente", "desde": "2026-11-01"}, 400, "RANGO_REQUERIDO"),
        ({"desde": "2025-01-01", "hasta": "2026-12-03"}, 422, "RANGO_EXCEDIDO"),
    ],
)
def test_historial_exige_rango_salvo_pendientes_sin_fechas(
    http: TestClient, cuerpo: dict[str, Any], status: int, code: str
) -> None:
    _instalar_actor(("AUDITOR",), ("001",))

    r = http.post(BASE_HISTORIAL, json=cuerpo)

    assert r.status_code == status
    assert r.json()["code"] == code


def test_reporte_apr01_registrado_en_seguridad_y_ejecutable(
    http: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    defn = definicion.obtener("APR-01")
    assert defn is not None
    assert defn.base == "seguridad"

    ahora = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    filas = [
        _solicitud(
            101,
            codigo="APR_PARAMETRO",
            estado="Pendiente",
            fecha_solicitud=ahora - timedelta(days=5),
        )
    ]
    seg_conn = _FakeConn(filas, dias_alerta=3)
    coop_conn = _FakeConn([], dias_alerta=3)

    @contextmanager
    def fake_conexion(_base: str):
        yield seg_conn

    monkeypatch.setattr(rep_repo, "conexion_reportes", fake_conexion)
    monkeypatch.setattr(rep_repo, "registrar_ejecucion", lambda **_kw: None)
    monkeypatch.setattr(rep_aprobaciones, "_dias_alerta", lambda: 3)
    monkeypatch.setattr(rep_aprobaciones, "_organizacion", lambda _u: "org_1")
    app.dependency_overrides[cooperativa] = lambda: coop_conn
    simular_sesion(
        app,
        replace(usuario_con_roles("AUDITOR"), id_agencia="001", id_agencias=("001",)),
    )

    r = http.post(
        "/api/v1/reportes/APR-01/vista",
        json={"filtros": {"desde": "2026-11-01", "hasta": "2026-12-03"}},
    )

    assert r.status_code == 200
    datos = r.json()
    assert datos["total"] == 1
    assert datos["items"][0]["idSolicitud"] == 101
    assert datos["items"][0]["vencida"] == "Sí"


@pytest.mark.parametrize(
    "escenario", ["primero", "abierto", "programado", "hueco", "misma_cantidad"]
)
def test_detalle_politica_1071_conserva_el_corte_y_la_traza(
    http: TestClient, monkeypatch: pytest.MonkeyPatch, escenario: str
) -> None:
    from datetime import date
    from unittest.mock import MagicMock

    from app.modules.aprobaciones.congelacion import congelar
    from app.modules.aprobaciones.manejadores import Parametro
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.parametros import general, personal

    clave = personal.INTENTOS
    inicio = date(2026, 12, 30)
    propuesta = {
        "valor": "3" if escenario == "misma_cantidad" else "2",
        "vigenciaDesde": inicio.isoformat(),
    }
    fin = {"programado": date(2026, 12, 31), "hueco": date(2026, 12, 15)}.get(escenario)
    fechas = (
        []
        if escenario == "primero"
        else [
            ("3", date(2026, 12, 1), fin),
            ("2", date(2026, 11, 1), date(2026, 11, 30)),
        ]
    )
    historial = [
        {
            "Valor": valor,
            "VigenciaDesde": desde,
            "VigenciaHasta": hasta,
            "Estado": "A",
            "IdAgencia": None,
        }
        for valor, desde, hasta in fechas
    ]
    historial.extend(
        [{"Estado": "C", "IdAgencia": None}, {"Estado": "A", "IdAgencia": "002"}]
    )
    monkeypatch.setattr(general, "historial", lambda *_: historial)
    monkeypatch.setattr(general, "validar", lambda *_: {"EsSensible": True})
    monkeypatch.setattr(general, "version", lambda *_: "v1")
    plan = Parametro().preparar(
        MagicMock(), Objetivo("Parametro", clave, None), propuesta, date(2026, 12, 2)
    )
    assert plan.contenido == propuesta
    congelado = congelar(
        {
            "cambio": plan.contenido,
            "antes": plan.antes,
            "despues": plan.despues,
            "version": plan.version,
        }
    )
    fila = {
        **_solicitud(
            1071,
            codigo="PAR-EDITAR",
            agencia=None,
            fecha_solicitud=datetime(2026, 12, 2, tzinfo=UTC),
        ),
        "IdObjetivo": clave,
        "Contenido": congelado.texto,
        "HashContenido": congelado.huella,
    }
    historial.clear()
    _instalar_actor(("AUDITOR",), filas=[fila])
    monkeypatch.setattr(lecturas, "obtener", lambda *_: fila)
    ruta = "/api/v1/aprobaciones/1071"
    r = http.get(ruta, headers={"X-Request-Id": "detalle-1071"})
    assert r.status_code == 200
    assert r.headers["x-request-id"] == "detalle-1071"
    detalle = r.json()
    assert detalle["antes"] == {
        "clave": clave,
        "valores": [
            {
                "valor": v,
                "vigenciaDesde": d.isoformat(),
                "vigenciaHasta": h.isoformat() if h else None,
            }
            for v, d, h in fechas
        ],
    }
    assert detalle["despues"] == {"clave": clave, **propuesta}
    assert not detalle["puedeAprobar"]
    assert "hashContenido" not in detalle
    fila["Contenido"] = congelado.texto + " "
    error = http.get(ruta, headers={"X-Request-Id": "integridad-1071"})
    assert error.status_code == 409
    assert error.json()["traceId"] == error.headers["x-request-id"] == "integridad-1071"


def test_openapi_1071_coincide_con_el_detalle_publicado():
    import json
    from pathlib import Path

    from app.modules.parametros.personal import LIMITES

    ruta = "/api/v1/aprobaciones/{idSolicitud}"
    backend = Path(__file__).resolve().parents[2]

    def esquema(doc):
        return doc["paths"][ruta]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]

    actual = esquema(app.openapi())
    assert actual["$ref"] == "#/components/schemas/SolicitudDetalle"
    for archivo in ("contract/aprobaciones.json", "docs/seg-1069.openapi.json"):
        assert (
            esquema(json.loads((backend / archivo).read_text(encoding="utf8")))
            == actual
        )
    regla = actual["allOf"][0]
    condicion = regla["if"]["properties"]
    assert condicion["codigoTransaccion"]["const"] == "PAR-EDITAR"
    assert condicion["tipoObjetivo"]["const"] == "Parametro"
    assert set(condicion["idObjetivo"]["enum"]) == set(LIMITES)
    campos = regla["then"]["properties"]
    item = campos["antes"]["properties"]["valores"]["items"]
    assert set(item["required"]) == {"valor", "vigenciaDesde", "vigenciaHasta"}
    assert all(
        set(fila) == set(item["required"])
        for fila in campos["antes"]["examples"][0]["valores"]
    )
    assert set(campos["despues"]["required"]) == {"clave", "valor", "vigenciaDesde"}


def test_directorio_historico_no_aprobable_conserva_rechazo_cancelacion_y_traza(
    http, monkeypatch
):
    from unittest.mock import MagicMock

    from app.modules.aprobaciones import repositorio
    from app.modules.aprobaciones.congelacion import congelar
    from app.modules.auth.directorio import CODIGO, OPERACION_DIRECTORIO, PERMISO

    cambio = {
        "accion": "Cambio",
        "usuario": 7,
        "roles": ["CAJERO", "ASESOR"],
        "desde": "2026-12-28T08:00:00-05:00",
        "hasta": "2026-12-29T08:00:00-05:00",
        "soporte": False,
    }
    prueba = congelar(
        {
            "antes": {},
            "despues": {"accion": "Cambio", "roles": cambio["roles"]},
            "cambio": cambio,
            "version": "anterior",
        }
    )
    fila = {
        **_solicitud(
            152,
            codigo=CODIGO,
            agencia=None,
            fecha_solicitud=datetime(2026, 12, 27, tzinfo=UTC),
        ),
        "TipoObjetivo": "Directorio",
        "IdObjetivo": "7",
        "Contenido": prueba.texto,
        "HashContenido": prueba.huella,
    }
    _instalar_actor(("ADMIN",), filas=[fila])
    actor = Actor(
        "user_1",
        "org_1",
        None,
        1,
        ("ADMIN",),
        frozenset({OPERACION_DIRECTORIO.permiso_aprobacion}),
        (),
    )
    solicitante = replace(
        actor, sujeto="user_10", id_interno=10, permisos=frozenset({PERMISO})
    )
    motor = MagicMock()
    cola = Servicio(motor, MagicMock(), registro_inicial(), lambda *_: solicitante)
    monkeypatch.setattr(cola, "_catalogo", lambda *_: None)
    app.dependency_overrides[router.actual] = lambda: actor
    app.dependency_overrides[router.servicio] = lambda: cola
    monkeypatch.setattr(lecturas, "obtener", lambda *_: fila)
    monkeypatch.setattr(repositorio, "obtener", lambda *_: fila)
    ruta = "/api/v1/aprobaciones/152"
    headers = {"X-Request-Id": "directorio-historico-1070"}
    lectura = http.get(ruta, headers=headers)
    assert (
        lectura.status_code == 200
        and lectura.headers["x-request-id"] == "directorio-historico-1070"
    )
    detalle = lectura.json()
    assert not detalle["puedeAprobar"] and detalle["puedeRechazar"]
    assert detalle["antes"] == {} and "desde" not in detalle["despues"]
    assert lecturas.resumen(cola, solicitante, fila).puede_cancelar
    error = http.post(ruta + "/aprobar", json={}, headers=headers)
    assert error.status_code == 409, error.text
    assert "COMPARACION_INCOMPLETA" in error.text
    assert (
        error.json()["traceId"]
        == error.headers["x-request-id"]
        == "directorio-historico-1070"
    )
    motor.begin.return_value.__enter__.return_value.execute.assert_not_called()
    assert fila["Contenido"] == prueba.texto and fila["Estado"] == "Pendiente"
