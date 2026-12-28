from datetime import date, datetime
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.config.settings import Settings
from app.core.database.db import cooperativa
from app.core.security import audit
from app.modules.creditos import buro, buro_api
from tests.sesion import simular_sesion, usuario_con_roles

HOY = date(2026, 11, 29)
CLIENTE = {
    "ConsentimientoDatos": True,
    "FechaConsentimiento": datetime(2026, 11, 28),
    "TipoDocumento": "C",
    "Identificacion": "0100000000",
}
PETICION = {"idCliente": 8, "consentimientoTitular": True}
POST = "/creditos/buro/consultas"
GET = "/creditos/clientes/8/buro/vigente"


@pytest.fixture
def entorno(monkeypatch):
    app = FastAPI()
    app.include_router(buro_api.router)
    usuario = usuario_con_roles("ASESOR")
    simular_sesion(app, usuario)
    conn = MagicMock(spec=Connection)
    app.dependency_overrides[cooperativa] = lambda: conn
    monkeypatch.setattr(audit, "registrar", MagicMock())
    monkeypatch.setattr(buro_api, "hoy", lambda: HOY)
    monkeypatch.setattr(buro, "hoy", lambda: HOY)
    ajustes = Settings.model_construct(
        app_env="development",
        cre_buro_simulado_habilitado=True,
        cooperativa_db_server="localhost",
        seguridad_db_server="localhost",
    )
    monkeypatch.setattr(buro, "get_settings", lambda: ajustes)
    valor = MagicMock(
        side_effect={"CRE_BURO_ADAPTADOR": "simulado", "CRE_BURO_VIGENCIA_DIAS": 30}.get
    )
    monkeypatch.setattr(buro.general, "valor", lambda _, clave, __: valor(clave))
    proveedor = MagicMock(wraps=buro.ProveedorSimulado())
    monkeypatch.setitem(buro._PROVEEDORES, "simulado", proveedor)
    return TestClient(app), conn, proveedor, valor


def _fila(entorno, sentencia, datos, *, una=False):
    resultado = MagicMock()
    filas = resultado.mappings.return_value
    if una:
        filas.one.return_value = datos
    else:
        filas.one_or_none.return_value = datos
    entorno[sentencia] = resultado


@pytest.fixture
def filas(entorno):
    _, conn, _, _ = entorno
    resultados = {}
    _fila(resultados, buro._CLIENTE, CLIENTE)
    _fila(resultados, buro._CLIENTE_CON_BLOQUEO, CLIENTE)
    _fila(resultados, buro._VIGENTE, None)
    conn.execute.side_effect = lambda sql, _: resultados.get(sql, MagicMock())
    return resultados


def _reporte():
    return {
        **buro.ProveedorSimulado().consultar("C", "0100000000").model_dump(),
        "id_reporte": 31,
        "id_cliente": 8,
        "fecha_consulta": datetime(2026, 11, 29, 15),
        "vigente_hasta": date(2026, 12, 28),
    }


def test_consulta_simulada_persiste_y_audita_con_el_alcance_del_asesor(entorno, filas):
    api, conn, proveedor, _ = entorno
    _fila(filas, buro._INSERTAR, _reporte(), una=True)
    respuesta = api.post(POST, json=PETICION)
    assert respuesta.status_code == 201
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert respuesta.json() == {
        "idReporte": 31,
        "idCliente": 8,
        "score": 720,
        "diasMoraMaxima": 15,
        "operacionesCastigadas": 0,
        "deudaSistema": "1250.00",
        "historialPositivo": 24,
        "historialFraude": False,
        "fechaConsulta": "2026-11-29T15:00:00Z",
        "fechaReporte": "2026-11-29",
        "vigenteHasta": "2026-12-28",
        "origen": "Simulado",
    }
    proveedor.consultar.assert_called_once_with("C", "0100000000")
    llamadas = conn.execute.call_args_list
    assert llamadas[0].args == (
        buro._CLIENTE_CON_BLOQUEO,
        {"cliente": 8, "agencia": "001"},
    )
    assert llamadas[2].args[1]["vigente_hasta"] == date(2026, 12, 28)
    evento = llamadas[3].args[1]
    assert evento["codigo"] == "CRE_BURO_CONSULTADO"
    assert "0100000000" not in evento["contenido"]
    assert "1250.00" not in evento["contenido"]


def test_reintento_y_lectura_reusan_reporte_sin_consultar_proveedor(entorno, filas):
    api, conn, proveedor, valor = entorno
    _fila(filas, buro._VIGENTE, _reporte())
    consulta = api.post(POST, json=PETICION)
    lectura = api.get(GET)
    assert consulta.status_code == lectura.status_code == 200
    assert lectura.headers["Cache-Control"] == "no-store"
    assert consulta.json() == lectura.json()
    proveedor.consultar.assert_not_called()
    valor.assert_not_called()
    assert all(
        llamada.args[0] != buro._INSERTAR for llamada in conn.execute.call_args_list
    )


@pytest.mark.parametrize(
    "cambio",
    [
        {"app_env": "production"},
        {"app_env": "staging"},
        {"cre_buro_simulado_habilitado": False},
        {"cooperativa_db_server": "sql.example.com"},
        {"seguridad_db_server": "sql.example.com"},
    ],
)
def test_simulador_solo_consulta_en_laboratorio_habilitado(
    entorno, filas, monkeypatch, cambio
):
    api, conn, proveedor, _ = entorno
    ajustes = buro.get_settings().model_copy(update=cambio)
    monkeypatch.setattr(buro, "get_settings", lambda: ajustes)

    respuesta = api.post(POST, json=PETICION)

    assert respuesta.status_code == 503
    assert respuesta.json()["code"] == "BURO_NO_DISPONIBLE"
    proveedor.consultar.assert_not_called()
    assert conn.execute.call_args_list[1].args[1]["permitir_simulado"] is False
    assert conn.execute.call_count == 2


def test_proveedor_con_otro_nombre_no_puede_devolver_un_simulado_en_produccion(
    entorno, filas, monkeypatch
):
    api, conn, proveedor, valor = entorno
    ajustes = buro.get_settings().model_copy(update={"app_env": "production"})
    monkeypatch.setattr(buro, "get_settings", lambda: ajustes)
    monkeypatch.setitem(buro._PROVEEDORES, "servicio", proveedor)
    valor.side_effect = ["servicio", 30]

    respuesta = api.post(POST, json=PETICION)

    assert respuesta.status_code == 503
    proveedor.consultar.assert_called_once()
    assert conn.execute.call_count == 2


@pytest.mark.parametrize(
    "titular",
    [
        {**CLIENTE, "ConsentimientoDatos": False},
        {**CLIENTE, "FechaConsentimiento": None},
        {**CLIENTE, "FechaConsentimiento": datetime(2026, 11, 30, 5)},
    ],
)
def test_sin_consentimiento_registrado_no_permite_consultar_ni_leer(
    entorno, filas, titular
):
    api, conn, proveedor, _ = entorno
    _fila(filas, buro._CLIENTE, titular)
    _fila(filas, buro._CLIENTE_CON_BLOQUEO, titular)
    for respuesta in (api.post(POST, json=PETICION), api.get(GET)):
        assert respuesta.status_code == 422
        assert respuesta.json()["code"] == "CONSENTIMIENTO_REQUERIDO"
    proveedor.consultar.assert_not_called()
    assert conn.execute.call_count == 2


def test_post_exige_confirmacion_y_solo_admite_los_campos_de_consulta(entorno, filas):
    api, conn, _, _ = entorno
    respuesta = api.post(POST, json={**PETICION, "consentimientoTitular": False})
    assert respuesta.status_code == 422
    assert respuesta.json()["code"] == "CONSENTIMIENTO_REQUERIDO"
    assert api.post(POST, json={**PETICION, "score": 900}).status_code == 400
    conn.execute.assert_not_called()


@pytest.mark.parametrize(
    ("ajuste", "error"),
    [
        (None, buro.ProveedorNoDisponible()),
        (None, TimeoutError()),
        ("desconocido", None),
        (0, None),
        (True, None),
        (3651, None),
        (problema(404, "PARAMETRO_NO_ENCONTRADO", "Falta configurar"), None),
    ],
)
def test_proveedor_no_disponible_falla_antes_de_persistir(
    entorno, filas, ajuste, error
):
    api, conn, proveedor, valor = entorno
    proveedor.consultar.side_effect = error
    if isinstance(ajuste, Exception):
        valor.side_effect = ajuste
    elif ajuste is not None:
        valor.side_effect = (
            [ajuste, 30] if isinstance(ajuste, str) else ["simulado", ajuste]
        )
    respuesta = api.post(POST, json=PETICION)
    assert respuesta.status_code == 503
    assert respuesta.json()["code"] == "BURO_NO_DISPONIBLE"
    assert [llamada.args[0] for llamada in conn.execute.call_args_list] == [
        buro._CLIENTE_CON_BLOQUEO,
        buro._VIGENTE,
    ]


def test_reporte_fechado_en_el_futuro_se_rechaza(entorno, filas):
    api, conn, proveedor, _ = entorno
    datos = buro.ProveedorSimulado().consultar("C", "0100000000")
    proveedor.consultar.return_value = datos.model_copy(
        update={"fecha_reporte": date(2026, 12, 1)}
    )
    assert api.post(POST, json=PETICION).status_code == 503
    assert conn.execute.call_count == 2


def test_distingue_cliente_fuera_de_alcance_de_cliente_sin_reporte(entorno, filas):
    api, _, _, _ = entorno
    assert api.get(GET).json()["code"] == "BURO_SIN_REPORTE_VIGENTE"
    _fila(filas, buro._CLIENTE, None)
    assert api.get(GET).json()["code"] == "CLIENTE_NO_ENCONTRADO"
