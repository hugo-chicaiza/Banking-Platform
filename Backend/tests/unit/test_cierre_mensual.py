"""E4-07 (#385): cierre mensual con aprobación (CON-CIERRE-MENSUAL en E0-08).

Sin BD: se monkeypatchea el repositorio del cierre mensual, la identidad de E0-08
(`actual`) y la cola de aprobaciones (`servicio`). El cierre real lo hace
usp_CerrarPeriodo al aprobarse; aquí se prueba que la API valida, crea la solicitud o
responde 409 sin crear nada, y que la aplicación vuelve a verificar con el applock.
"""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.contabilidad import cierre_mensual, repository, service
from app.modules.contabilidad import cierre_mensual_repository as repo_mes
from app.modules.contabilidad import seguro_depositos_repository as repo_seguro
from tests.sesion import simular_sesion, usuario_con_roles

_URL = "/api/v1/contabilidad/periodos/2026/6/cierre"
_AHORA = datetime(2026, 12, 2, 10, 15)
_ROLES = ("CONTADOR", "ADMIN", "SUPERVISOR")


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


def _error_bd(numero: int) -> IntegrityError:
    return IntegrityError(
        "EXEC ...", {}, Exception(f"[42000] mensaje ({numero}) (SQLExecDirectW)")
    )


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def datos(monkeypatch):
    """Un mes ABIERTO que cumple todo; cada prueba cambia lo que necesita."""
    estado: dict = {
        "periodo": {"estado": "ABIERTO", "fecha_cierre": None},
        "anteriores": [],
        "dias": {"contables": 22, "sin_cerrar": 0, "primero_sin_cerrar": None},
        "sin_contabilizar": 0,
        "descuadrados": 0,
        "solicitud": None,
        "cerrados": [],
        "bloqueos_periodo": [],
        "error_cierre": None,
        "consultas_solicitud": [],
    }

    def periodo(conn, anio, mes, *, bloquear=False):
        if bloquear:
            estado["bloqueos_periodo"].append((anio, mes))
        return estado["periodo"]

    def cerrar(conn, anio, mes, cerrado_por):
        if estado["error_cierre"] is not None:
            raise estado["error_cierre"]
        estado["cerrados"].append((anio, mes, cerrado_por))

    def solicitud(org, codigo, tipo, id_):
        estado["consultas_solicitud"].append((org, codigo, tipo, id_))
        return estado["solicitud"]

    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(repo_mes, "periodo", periodo)
    monkeypatch.setattr(
        repo_mes, "meses_anteriores_abiertos", lambda c, a, m: estado["anteriores"]
    )
    monkeypatch.setattr(repo_mes, "dias_del_mes", lambda c, d, h: estado["dias"])
    monkeypatch.setattr(
        repo_mes,
        "asientos_sin_contabilizar",
        lambda c, a, m: estado["sin_contabilizar"],
    )
    monkeypatch.setattr(
        repo_mes, "asientos_descuadrados", lambda c, a, m: estado["descuadrados"]
    )
    monkeypatch.setattr(repo_mes, "cerrar_periodo", cerrar)
    monkeypatch.setattr(repo_mes, "solicitud_en_curso", solicitud)
    # E4-09: la contribución al Seguro de Depósitos está pagada
    monkeypatch.setattr(
        repo_seguro, "contribucion_pendiente", lambda c, d, h: Decimal(0)
    )
    return estado


@pytest.fixture
def cola(monkeypatch):
    """Identidad y cola de E0-08 falsas: registran la solicitud creada."""
    estado: dict = {"solicitudes": [], "error": None}

    def actual(usuario):
        return Actor(
            usuario.id_usuario,
            "org_prueba",
            None,
            1,
            tuple(usuario.roles),
            frozenset(usuario.permisos),
            ("001",),
        )

    def solicitar(actor, codigo, objetivo, contenido, hoy, contexto):
        if estado["error"] is not None:
            raise estado["error"]
        estado["solicitudes"].append(
            (actor, codigo, objetivo, contenido, hoy, contexto)
        )
        return 901

    monkeypatch.setattr(aprobaciones, "actual", actual)
    monkeypatch.setattr(
        aprobaciones, "servicio", lambda: SimpleNamespace(solicitar=solicitar)
    )
    return estado


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles, acceso_todas_agencias=False
        ),
    )
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Mes
# ---------------------------------------------------------------------------


def test_mes_calcula_id_y_limites():
    assert cierre_mensual.Mes(2026, 2).id == "2026-02"
    assert cierre_mensual.Mes(2028, 2).hasta == date(2028, 2, 29)
    assert cierre_mensual.Mes(2026, 12).desde == date(2026, 12, 1)
    assert cierre_mensual.Mes(2026, 12).hasta == date(2026, 12, 31)


def test_objetivo_ida_y_vuelta():
    objetivo = cierre_mensual.objetivo_periodo(cierre_mensual.Mes(2026, 6))

    assert objetivo == Objetivo("PeriodoContable", "2026-06", None)
    assert cierre_mensual.mes_de_objetivo(objetivo) == cierre_mensual.Mes(2026, 6)


@pytest.mark.parametrize(
    "objetivo",
    [
        Objetivo("PeriodoContable", "2026-13", None),
        Objetivo("PeriodoContable", "2026-6", None),
        Objetivo("AsientoContable", "2026-06", None),
    ],
)
def test_objetivo_invalido_es_422(objetivo):
    with pytest.raises(HTTPException) as error:
        cierre_mensual.mes_de_objetivo(objetivo)

    assert _codigo(error) == "OBJETIVO_INVALIDO"


# ---------------------------------------------------------------------------
# GET: consulta
# ---------------------------------------------------------------------------


def test_consulta_de_mes_que_cumple_todo(client, datos):
    r = client.get(_URL)

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["estado"] == "ABIERTO"
    assert cuerpo["puedeSolicitar"] is True
    assert cuerpo["solicitud"] is None
    assert [p["codigo"] for p in cuerpo["pasos"]] == [
        "MESES_ANTERIORES",
        "DIAS_SIN_CERRAR",
        "ASIENTOS_SIN_CONTABILIZAR",
        "ASIENTOS_DESCUADRADOS",
        "CONTRIBUCION_NO_PAGADA",
    ]
    assert {p["estado"] for p in cuerpo["pasos"]} == {"OK"}
    # Sin organización en la sesión no se consulta SeguridadDB
    assert datos["consultas_solicitud"] == []


def test_consulta_con_dias_sin_cerrar_no_permite_solicitar(client, datos):
    datos["dias"] = {
        "contables": 22,
        "sin_cerrar": 22,
        "primero_sin_cerrar": date(2026, 6, 1),
    }

    cuerpo = client.get(_URL).json()

    assert cuerpo["puedeSolicitar"] is False
    (dias,) = [p for p in cuerpo["pasos"] if p["codigo"] == "DIAS_SIN_CERRAR"]
    assert dias["estado"] == "FALLIDO"
    assert dias["cantidad"] == 22
    assert "2026-06-01" in dias["detalle"]


def test_consulta_de_mes_sin_dias_contables_falla(client, datos):
    datos["dias"] = {"contables": 0, "sin_cerrar": 0, "primero_sin_cerrar": None}

    cuerpo = client.get(_URL).json()

    (dias,) = [p for p in cuerpo["pasos"] if p["codigo"] == "DIAS_SIN_CERRAR"]
    assert dias["estado"] == "FALLIDO"
    assert cuerpo["puedeSolicitar"] is False


def test_consulta_muestra_la_solicitud_en_curso(client, datos):
    simular_sesion(
        app, replace(usuario_con_roles("CONTADOR"), id_organizacion="org_prueba")
    )
    datos["solicitud"] = {
        "id_solicitud": 901,
        "estado": "Pendiente",
        "fecha_solicitud": datetime(2026, 12, 1, 9, 0),
    }

    cuerpo = client.get(_URL).json()

    assert cuerpo["puedeSolicitar"] is False
    assert cuerpo["solicitud"]["idSolicitud"] == 901
    assert datos["consultas_solicitud"] == [
        ("org_prueba", "CON-CIERRE-MENSUAL", "PeriodoContable", "2026-06")
    ]


def test_consulta_de_mes_cerrado_no_corre_pasos(client, datos):
    datos["periodo"] = {
        "estado": "CERRADO",
        "fecha_cierre": datetime(2026, 7, 3, 18, 0),
    }
    datos["dias"] = None  # fallaría si se consultara

    cuerpo = client.get(_URL).json()

    assert cuerpo["estado"] == "CERRADO"
    assert cuerpo["pasos"] == []
    assert cuerpo["puedeSolicitar"] is False


def test_consulta_de_mes_inexistente_es_404(client, datos):
    datos["periodo"] = None

    r = client.get(_URL)

    assert r.status_code == 404
    assert r.json()["code"] == "PERIODO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/contabilidad/periodos/2026/13/cierre",
        "/api/v1/contabilidad/periodos/1999/6/cierre",
    ],
)
def test_mes_o_anio_fuera_de_rango_es_400(client, datos, url):
    r = client.get(url)

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


# ---------------------------------------------------------------------------
# POST: solicitud
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", _ROLES)
def test_solicitud_crea_la_aprobacion(client, datos, cola, eventos_auditados, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(_URL)

    assert r.status_code == 202
    assert r.json() == {
        "idSolicitud": 901,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    ((actor, codigo, objetivo, contenido, hoy, contexto),) = cola["solicitudes"]
    assert actor.sujeto == "user_prueba"
    assert codigo == "CON-CIERRE-MENSUAL"
    assert objetivo == Objetivo("PeriodoContable", "2026-06", None)
    assert contenido == {"anio": 2026, "mes": 6}
    assert hoy == date(2026, 12, 2)
    assert isinstance(contexto, ContextoAuditoria)
    assert datos["cerrados"] == []  # el mes se cierra al aprobarse
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == (
        "CON_CIERRE_MENSUAL_SOLICITADO",
        "Exitoso",
    )
    assert evento.id_registro == "2026-06"
    assert "solicitud=901" in evento.descripcion


def test_solicitud_con_dias_sin_cerrar_es_409_sin_crear_nada(
    client, datos, cola, eventos_auditados
):
    datos["dias"] = {
        "contables": 22,
        "sin_cerrar": 22,
        "primero_sin_cerrar": date(2026, 6, 1),
    }
    datos["sin_contabilizar"] = 2

    r = client.post(_URL)

    assert r.status_code == 409
    cuerpo = r.json()
    assert cuerpo["code"] == "PERIODO_CON_PENDIENTES"
    assert [b.split(":")[0] for b in cuerpo["bloqueos"]] == [
        "DIAS_SIN_CERRAR",
        "ASIENTOS_SIN_CONTABILIZAR",
    ]
    assert cola["solicitudes"] == []
    bloqueo, solicitud = eventos_auditados
    assert (bloqueo.accion, bloqueo.resultado) == (
        "CON_CIERRE_MENSUAL_BLOQUEADO",
        "Fallido",
    )
    assert "pasos=DIAS_SIN_CERRAR,ASIENTOS_SIN_CONTABILIZAR" in bloqueo.descripcion
    # La solicitud no se creó: nunca queda como Exitoso
    assert (solicitud.accion, solicitud.resultado) == (
        "CON_CIERRE_MENSUAL_SOLICITADO",
        "Fallido",
    )
    assert "motivo=PERIODO_CON_PENDIENTES" in solicitud.descripcion


def test_mes_anterior_abierto_manda_sobre_los_demas(client, datos, cola):
    datos["anteriores"] = ["2026-05"]
    datos["descuadrados"] = 1

    r = client.post(_URL)

    assert r.status_code == 409
    cuerpo = r.json()
    assert cuerpo["code"] == "PERIODO_ANTERIOR_ABIERTO"
    assert cuerpo["bloqueos"][0].startswith("MESES_ANTERIORES:")
    assert "2026-05" in cuerpo["bloqueos"][0]
    assert cuerpo["bloqueos"][1].startswith("ASIENTOS_DESCUADRADOS:")
    assert cola["solicitudes"] == []


def test_solicitud_de_mes_cerrado_es_409(client, datos, cola):
    datos["periodo"] = {"estado": "CERRADO", "fecha_cierre": _AHORA}

    r = client.post(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_YA_CERRADO"
    assert cola["solicitudes"] == []


def test_solicitud_de_mes_inexistente_es_404(client, datos, cola):
    datos["periodo"] = None

    r = client.post(_URL)

    assert r.status_code == 404
    assert r.json()["code"] == "PERIODO_NO_ENCONTRADO"
    assert cola["solicitudes"] == []


def test_solicitud_repetida_es_409(client, datos, cola):
    cola["error"] = problema(
        409, "SOLICITUD_YA_PENDIENTE", "Ya existe una solicitud pendiente."
    )

    r = client.post(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"


@pytest.mark.parametrize("rol", ["CAJERO", "ASESOR", "AUDITOR"])
def test_otros_roles_no_solicitan(client, datos, cola, rol):
    simular_sesion(app, usuario_con_roles(rol))

    assert client.post(_URL).status_code == 403
    assert client.get(_URL).status_code == 403
    assert cola["solicitudes"] == []


def test_la_solicitud_no_acepta_cuerpo(client, datos, cola):
    r = client.post(_URL, json={"cerrar": True}, params={"forzar": "1"})

    assert r.status_code == 400
    assert cola["solicitudes"] == []


# ---------------------------------------------------------------------------
# E0-08: operación, preparación y aplicación
# ---------------------------------------------------------------------------


def test_operacion_registrada_en_e008():
    operacion = registro_inicial().obtener("CON-CIERRE-MENSUAL", "PeriodoContable")

    assert operacion is cierre_mensual.OPERACION_CIERRE_MENSUAL
    assert operacion.base == "cooperativa"
    assert operacion.roles_ejecucion == frozenset(_ROLES)
    assert operacion.permiso_aprobacion == "con-plantilla-aprobar"
    assert operacion.evento_ejecucion == "CON_CIERRE_MENSUAL"
    assert operacion.solicitud_directa is False
    assert operacion.aplicar_con_aprobador is cierre_mensual.cerrar


def test_preparar_exige_precondiciones(conn, datos):
    manejador = cierre_mensual.AprobacionCierreMensual()
    objetivo = Objetivo("PeriodoContable", "2026-06", None)

    plan = manejador.preparar(conn, objetivo, {}, date(2026, 12, 2))
    assert plan.despues == {"periodo": "2026-06", "estado": "CERRADO"}
    assert plan.version == manejador.version(conn, objetivo)

    datos["sin_contabilizar"] = 1
    with pytest.raises(HTTPException) as error:
        manejador.preparar(conn, objetivo, {}, date(2026, 12, 2))
    assert _codigo(error) == "PERIODO_CON_PENDIENTES"


def test_version_cambia_si_el_mes_se_cierra(conn, datos):
    manejador = cierre_mensual.AprobacionCierreMensual()
    objetivo = Objetivo("PeriodoContable", "2026-06", None)
    antes = manejador.version(conn, objetivo)

    datos["periodo"] = {"estado": "CERRADO", "fecha_cierre": _AHORA}

    assert manejador.version(conn, objetivo) != antes


def test_aplicar_sin_aprobador_no_se_usa(conn):
    with pytest.raises(RuntimeError):
        cierre_mensual.AprobacionCierreMensual().aplicar(
            conn, Objetivo("PeriodoContable", "2026-06", None), {}, "user", 1
        )


def test_cerrar_toma_el_applock_verifica_y_cierra(conn, datos, monkeypatch):
    orden: list[str] = []
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: orden.append("applock")
    )

    cierre_mensual.cerrar(conn, Objetivo("PeriodoContable", "2026-06", None), 42)

    assert orden == ["applock"]
    assert datos["bloqueos_periodo"] == [(2026, 6)]
    assert datos["cerrados"] == [(2026, 6, 42)]


def test_cerrar_revalida_con_el_applock(conn, datos, monkeypatch):
    monkeypatch.setattr(repository, "bloquear_contabilizacion", lambda c: None)
    # Entre la solicitud y la aprobación alguien dejó un asiento en borrador
    datos["sin_contabilizar"] = 1

    with pytest.raises(HTTPException) as error:
        cierre_mensual.cerrar(conn, Objetivo("PeriodoContable", "2026-06", None), 42)

    assert _codigo(error) == "PERIODO_CON_PENDIENTES"
    assert datos["cerrados"] == []


def test_cerrar_mes_ya_cerrado_es_409(conn, datos, monkeypatch):
    monkeypatch.setattr(repository, "bloquear_contabilizacion", lambda c: None)
    datos["periodo"] = {"estado": "CERRADO", "fecha_cierre": _AHORA}

    with pytest.raises(HTTPException) as error:
        cierre_mensual.cerrar(conn, Objetivo("PeriodoContable", "2026-06", None), 42)

    assert _codigo(error) == "PERIODO_YA_CERRADO"
    assert datos["cerrados"] == []


@pytest.mark.parametrize(
    ("numero", "status", "codigo", "bloqueos"),
    [
        (51501, 404, "PERIODO_NO_ENCONTRADO", None),
        (51502, 409, "PERIODO_YA_CERRADO", None),
        (56001, 409, "PERIODO_YA_CERRADO", None),
        (51503, 409, "PERIODO_ANTERIOR_ABIERTO", ["MESES_ANTERIORES"]),
        (51505, 409, "PERIODO_CON_PENDIENTES", ["DIAS_SIN_CERRAR"]),
        (56013, 409, "PERIODO_CON_PENDIENTES", ["DIAS_SIN_CERRAR"]),
        (51506, 409, "PERIODO_CON_PENDIENTES", ["ASIENTOS_SIN_CONTABILIZAR"]),
        (56002, 409, "PERIODO_CON_PENDIENTES", ["ASIENTOS_SIN_CONTABILIZAR"]),
        (51504, 409, "PERIODO_CON_PENDIENTES", ["ASIENTOS_DESCUADRADOS"]),
    ],
)
def test_errores_del_procedimiento_y_del_trigger(
    conn, datos, monkeypatch, numero, status, codigo, bloqueos
):
    monkeypatch.setattr(repository, "bloquear_contabilizacion", lambda c: None)
    datos["error_cierre"] = _error_bd(numero)

    with pytest.raises(HTTPException) as error:
        cierre_mensual.cerrar(conn, Objetivo("PeriodoContable", "2026-06", None), 42)

    assert error.value.status_code == status
    detalle = cast(dict, error.value.detail)
    assert detalle["code"] == codigo
    assert detalle.get("bloqueos") == bloqueos


def test_error_desconocido_usa_la_traduccion_general(conn, datos, monkeypatch):
    monkeypatch.setattr(repository, "bloquear_contabilizacion", lambda c: None)
    datos["error_cierre"] = _error_bd(99999)

    with pytest.raises(HTTPException) as error:
        cierre_mensual.cerrar(conn, Objetivo("PeriodoContable", "2026-06", None), 42)

    assert cast(dict, error.value.detail)["code"] not in {
        "PERIODO_CON_PENDIENTES",
        "PERIODO_YA_CERRADO",
    }


# ---------------------------------------------------------------------------
# Registro de pasos (E9-14, E6-05)
# ---------------------------------------------------------------------------


def test_registrar_paso_se_ejecuta_al_final(client, datos, monkeypatch):
    monkeypatch.setattr(cierre_mensual, "PASOS", list(cierre_mensual.PASOS))
    cierre_mensual.registrar_paso(
        cierre_mensual.PasoMes(
            "CARTERA_MENSUAL",
            "Provisiones de cartera",
            lambda c, m: cierre_mensual.Resultado("FALLIDO", 3, "3 créditos."),
        )
    )

    cuerpo = client.get(_URL).json()

    assert cuerpo["pasos"][-1]["codigo"] == "CARTERA_MENSUAL"
    assert cuerpo["puedeSolicitar"] is False


def test_registrar_paso_repetido_falla(monkeypatch):
    monkeypatch.setattr(cierre_mensual, "PASOS", list(cierre_mensual.PASOS))
    paso = cierre_mensual.PASOS[0]

    with pytest.raises(ValueError):
        cierre_mensual.registrar_paso(paso)
