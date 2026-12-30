from hashlib import sha256
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad
from app.modules.parametros import diseno_comprobante, personalizacion_api
from app.modules.transacciones import comprobante_verificacion
from app.modules.transacciones.router import router
from tests.sesion import simular_sesion, usuario_con_roles

_VERIFICAR = "/transacciones/comprobantes/verificar"
_ENTREGA = "/transacciones/1/comprobante/envio-simulado"
_DISENO = "/personalizacion/comprobantes/ventanilla"
_CODIGO = "A" * 32


@pytest.fixture
def api():
    app = FastAPI()
    app.include_router(router)
    app.include_router(personalizacion_api.router)
    conn = MagicMock()

    @app.middleware("http")
    async def contexto(request, call_next):
        with en_entidad(Entidad(41, "org_sintetica")):
            return await call_next(request)

    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CAJERO"))
    with TestClient(app) as cliente:
        yield app, cliente, conn


def test_verificacion_calcula_coincidencia_y_usa_el_ambito_de_la_sesion(api):
    app, cliente, conn = api
    huella = sha256(b"PDF emitido")
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.scalar_one_or_none.return_value = huella.digest()
    payload = {"codigo": _CODIGO.lower(), "sha256": huella.hexdigest()}
    assert cliente.post(_VERIFICAR, json=payload).json() == {"valido": True}
    assert conn.execute.call_args.args[1] == {
        "entidad": 41,
        "agencia": "001",
        "codigo": _CODIGO,
    }
    assert cliente.post(_VERIFICAR, json={**payload, "sha256": "0" * 64}).json() == {
        "valido": False
    }
    conn.execute.return_value.scalar_one_or_none.return_value = None
    assert cliente.post(_VERIFICAR, json=payload).json() == {"valido": False}
    assert (
        cliente.post(_VERIFICAR, json={**payload, "idEntidad": 42}).status_code == 400
    )
    conn.execute.return_value.scalar.return_value = 0
    assert cliente.post(_VERIFICAR, json=payload).status_code == 503
    conn.reset_mock()
    simular_sesion(app, usuario_con_roles("ASESOR"))
    assert cliente.post(_VERIFICAR, json=payload).status_code == 403
    conn.execute.assert_not_called()


def test_entrega_simulada_registra_la_copia_emitida_dentro_de_la_transaccion(
    api, monkeypatch
):
    _, cliente, conn = api
    auditoria = MagicMock()
    monkeypatch.setattr(comprobante_verificacion, "auditar", auditoria)
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.scalar_one_or_none.return_value = 25
    assert cliente.post(_ENTREGA).json() == {"estado": "SIMULADO"}
    assert conn.execute.call_args.args[1] == {
        "entidad": 41,
        "agencia": "001",
        "actor": 1,
        "id": 1,
    }
    assert auditoria.call_args.args[0] == "TRX_COMPROBANTE_ENVIO_SIMULADO"
    assert auditoria.call_args.args[-1] == "25"
    evento = auditoria.return_value.__enter__.return_value
    evento.confirmar.assert_called_once_with(
        conn, cambios={"idTransaccion": 1, "estado": "SIMULADO"}
    )
    conn.execute.return_value.scalar_one_or_none.return_value = None
    assert cliente.post(_ENTREGA).status_code == 404
    evento.confirmar.assert_called_once()


def test_admin_guarda_diseno_como_datos_y_otro_rol_no_accede(api, monkeypatch):
    app, cliente, conn = api
    auditoria = MagicMock()
    monkeypatch.setattr(personalizacion_api, "auditar", auditoria)
    diseno = {"titulo": "<b>Título</b>", "pie": "{{ datos }}", "formato": "COMPACTO"}
    assert cliente.get(_DISENO).status_code == 403
    assert cliente.put(_DISENO, json=diseno).status_code == 403
    conn.execute.assert_not_called()
    simular_sesion(app, usuario_con_roles("ADMIN"))
    conn.execute.return_value.scalar.return_value = None
    assert cliente.get(_DISENO).json() == {
        "titulo": "Comprobante de ventanilla",
        "pie": None,
        "formato": "ESTANDAR",
    }
    assert cliente.put(_DISENO, json=diseno).status_code == 503
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = diseno
    assert cliente.get(_DISENO).json() == diseno
    assert cliente.put(_DISENO, json=diseno).json() == diseno
    assert conn.execute.call_args.args[1] == {"entidad": 41, **diseno}
    assert cliente.put(_DISENO, json={**diseno, "formato": "otro"}).status_code == 422
    assert (
        cliente.put(_DISENO, json={**diseno, "titulo": "Línea\ndoble"}).status_code
        == 422
    )
    assert cliente.put(_DISENO, json={**diseno, "idEntidad": 42}).status_code == 422


def test_registro_de_impresion_usa_la_huella_del_pdf_y_exige_contexto():
    conn = MagicMock()
    parametros = {"id": 1, "tipo": "Original", "actor": 7}
    with pytest.raises(HTTPException) as error:
        comprobante_verificacion.registrar_impresion(conn, parametros, _CODIGO, b"PDF")
    assert error.value.status_code == 403
    conn.execute.assert_not_called()
    with en_entidad(Entidad(41, "org_sintetica")):
        comprobante_verificacion.registrar_impresion(conn, parametros, _CODIGO, b"PDF")
    assert conn.execute.call_args.args[1] == {
        **parametros,
        "entidad": 41,
        "codigo": _CODIGO,
        "huella": sha256(b"PDF").digest(),
    }


@pytest.mark.parametrize("pie", ["Línea\ndoble", "Carácter fuera del PDF 😀"])
def test_diseno_rechaza_texto_multilinea_y_suplementario(pie):
    with pytest.raises(ValidationError):
        diseno_comprobante.DisenoComprobante(titulo="Título permitido", pie=pie)
