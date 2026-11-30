from dataclasses import replace
from datetime import date, datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.contabilidad import calendario_service as calendario
from app.modules.contabilidad import corte_workos
from app.modules.seguridad import funciones
from tests.sesion import simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad"


@pytest.fixture
def cliente():
    app.dependency_overrides[cooperativa] = lambda: Mock()
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("hoy", "estado", "esperado"),
    [
        (datetime(2027, 10, 31, 23, 59, 59), (0, 0), False),
        (datetime(2027, 11, 1), (0, 0), True),
        (datetime(2027, 11, 1), (366, 11), True),
        (datetime(2027, 11, 1), (366, 12), False),
    ],
)
def test_aviso_desde_noviembre(monkeypatch, hoy, estado, esperado):
    monkeypatch.setattr(calendario, "_ahora", lambda conn: hoy)
    consultar = Mock(return_value=estado)
    monkeypatch.setattr(calendario, "_estado", consultar)
    conn = Mock()

    assert calendario.aviso_calendario_siguiente(conn) is esperado
    if hoy.month == 11:
        consultar.assert_called_once_with(conn, 2028)
    else:
        consultar.assert_not_called()


def test_configuracion_faltante_es_problem_details_con_trace_id(cliente, monkeypatch):
    simular_sesion(app, usuario_con_roles("CONTADOR"))

    def sin_configuracion(*args):
        raise problema(409, "CONFIGURACION_CALENDARIO_FALTANTE", "Falta configuración.")

    monkeypatch.setattr(calendario, "generar_anual", sin_configuracion)
    respuesta = cliente.post(f"{_BASE}/calendario/2028")

    assert respuesta.status_code == 409
    assert respuesta.headers["content-type"].startswith("application/problem+json")
    assert respuesta.json()["code"] == "CONFIGURACION_CALENDARIO_FALTANTE"
    assert respuesta.json()["traceId"] == respuesta.headers["X-Request-Id"]


def test_auditor_puede_consultar_periodos_y_no_generar(cliente, monkeypatch):
    simular_sesion(app, usuario_con_roles("AUDITOR"))
    monkeypatch.setattr(
        calendario,
        "consultar_periodos",
        lambda conn, anio: [
            {
                "id_periodo_contable": mes,
                "anio": anio,
                "mes": mes,
                "estado": "ABIERTO",
                "cerrado_por": None,
                "fecha_cierre": None,
            }
            for mes in range(1, 13)
        ],
    )

    periodos = cliente.get(f"{_BASE}/periodos", params={"anio": 2028})

    assert periodos.status_code == 200
    assert [fila["mes"] for fila in periodos.json()] == list(range(1, 13))
    assert cliente.post(f"{_BASE}/calendario/2028").status_code == 403


@pytest.mark.parametrize(
    ("metodo", "ruta", "servicio", "resultado", "exito"),
    [
        (
            "GET",
            "/calendario/2028",
            "consultar_anual",
            {"anio": 2028, "dias": [], "aviso_calendario_siguiente": False},
            200,
        ),
        ("GET", "/periodos?anio=2028", "consultar_periodos", [], 200),
        (
            "POST",
            "/calendario/2028",
            "generar_anual",
            {"anio": 2028, "dias_generados": 366, "periodos_generados": 12},
            201,
        ),
    ],
)
@pytest.mark.parametrize(
    ("rol", "operativa", "en_matriz"),
    [
        ("ADMIN", None, False),
        ("ADMIN", "002", False),
        ("SUPERVISOR", "002", False),
        ("ADMIN", "001", True),
    ],
)
def test_rutas_e405_exigen_matriz_operativa_aunque_este_asignada(
    cliente,
    monkeypatch,
    metodo,
    ruta,
    servicio,
    resultado,
    exito,
    rol,
    operativa,
    en_matriz,
):
    monkeypatch.setattr(funciones, "activa", lambda: False)
    usuario = replace(
        usuario_con_roles(rol),
        id_agencia="001",
        id_agencias=("001", "002"),
        cargar_agencia=lambda: operativa,
    )
    simular_sesion(app, usuario)
    operacion = Mock(return_value=resultado)
    monkeypatch.setattr(calendario, servicio, operacion)

    respuesta = cliente.request(metodo, f"{_BASE}{ruta}")

    if en_matriz:
        assert respuesta.status_code == exito
        operacion.assert_called_once()
    else:
        assert respuesta.status_code == 403
        assert respuesta.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
        operacion.assert_not_called()


@pytest.mark.parametrize("modo_funciones", [False, True])
@pytest.mark.parametrize(
    ("roles", "agencia", "esperado"),
    [
        (("ADMIN",), "001", 201),
        (("ADMIN",), None, 403),
        (("ADMIN",), "002", 403),
        (("CONTADOR",), "001", 201),
        (("CONTADOR",), "002", 403),
        (("SUPERVISOR",), "001", 403),
        (("ADMIN", "CAJERO"), "001", 403),
    ],
)
def test_generacion_institucional_exige_permiso_y_alcance(
    cliente, monkeypatch, roles, agencia, esperado, modo_funciones
):
    monkeypatch.setattr(funciones, "activa", lambda: modo_funciones)
    monkeypatch.setattr(
        funciones, "efectivos", lambda usuario: funciones.resolver({}, usuario)
    )
    usuario = replace(usuario_con_roles(*roles), id_agencia=agencia)
    simular_sesion(app, usuario)
    generar = Mock(
        return_value={"anio": 2028, "dias_generados": 366, "periodos_generados": 12}
    )
    monkeypatch.setattr(calendario, "generar_anual", generar)

    assert cliente.post(f"{_BASE}/calendario/2028").status_code == esperado
    assert generar.call_count == (1 if esperado == 201 else 0)


def test_admin_sin_permiso_workos_no_genera(cliente, monkeypatch):
    simular_sesion(
        app, replace(usuario_con_roles("ADMIN"), permisos=(), id_agencia="001")
    )
    generar = Mock()
    monkeypatch.setattr(calendario, "generar_anual", generar)

    respuesta = cliente.post(f"{_BASE}/calendario/2028")
    assert respuesta.status_code == 403
    assert respuesta.json()["code"] == "SIN_PERMISO"
    generar.assert_not_called()


@pytest.mark.parametrize(
    ("rol", "permisos", "agencia", "esperado"),
    [
        ("ADMIN", ("con-reclasificacion-aprobar",), "001", 200),
        ("ADMIN", ("con-reclasificacion-preparar",), "001", 403),
        ("ADMIN", ("con-reclasificacion-aprobar",), None, 403),
        ("SUPERVISOR", ("con-reclasificacion-aprobar",), "001", 403),
    ],
)
def test_corte_institucional_exige_permiso_de_aprobacion(
    cliente, monkeypatch, rol, permisos, agencia, esperado
):
    usuario = replace(usuario_con_roles(rol), id_agencia=agencia, permisos=permisos)
    simular_sesion(app, usuario)
    operar = Mock(return_value={"ok": True})
    monkeypatch.setattr(corte_workos, "operar", operar)

    respuesta = cliente.post(
        f"{_BASE}/cortes-e201/e92154e2-cd62-49a6-8fbd-c707dd06386b/aprobaciones",
        json={"hashPlan": "a" * 64, "comentario": "Prueba local"},
    )
    assert respuesta.status_code == esperado
    if esperado == 200:
        assert operar.call_args.args[:2] == ("APROBAR", usuario)
    else:
        operar.assert_not_called()


def test_proveedor_feriados_reutiliza_catalogo_e111(monkeypatch):
    conn = Mock()
    efectivos = {date(2028, 1, 4): 5}
    fuente = Mock(return_value=efectivos)
    importar = Mock(return_value=Mock(feriados_efectivos=fuente))
    monkeypatch.setattr(calendario, "import_module", importar)

    assert calendario.feriados_efectivos(conn, 2028) == efectivos
    importar.assert_called_once_with("app.modules.parametros.feriados")
    fuente.assert_called_once_with(conn, 2028)


def test_proveedor_feriados_pendiente_preserva_fallo_controlado(monkeypatch):
    error = ModuleNotFoundError(name="app.modules.parametros.feriados")
    monkeypatch.setattr(calendario, "import_module", Mock(side_effect=error))

    assert calendario.feriados_efectivos(Mock(), 2028) is None
