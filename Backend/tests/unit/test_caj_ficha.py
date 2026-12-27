from base64 import b64decode
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.security.auth import Usuario
from app.modules.caja import ficha
from app.modules.clientes import visibilidad


@pytest.mark.parametrize(
    "entrada",
    [
        {},
        {"cedula": "1234567890", "numeroCuenta": "1234567"},
        {"cedula": "12345"},
        {"numeroCuenta": "1' OR 1=1"},
        {"cedula": "1234567890", "idEntidad": 2},
        {"numeroCuenta": "123", "revelar": True},
    ],
)
def test_solo_una_clave(entrada):
    with pytest.raises(ValidationError):
        ficha.BuscarSocio.model_validate(entrada)


def test_mascara_alertas_y_muestras():
    cuenta = ficha._resumen(
        {
            "numero_cuenta": "0123456789",
            "estado": "Bloqueada",
            "tipo_cuenta": "Ahorro",
            "saldo": 100,
            "saldo_retenido": 20,
            "saldo_disponible": 80,
            "presencial": False,
            "codigo_tipo": "AHORRO",
        },
        "Activo",
    )
    assert cuenta.numero_cuenta == "******6789"
    assert cuenta.alertas == [
        "CUENTA_NO_ACTIVA",
        "PRODUCTO_SIN_OPERACION_PRESENCIAL",
        "SALDO_RETENIDO",
    ]
    for firma in (False, True):
        assert b64decode(ficha._ejemplo(firma, 1)).startswith(b"\x89PNG")


def test_permisos_efectivos(monkeypatch):
    # REQ asvs 8.2.3
    usuario = Usuario("u", "s", None, "", "", ("CAJERO",), ())
    monkeypatch.setattr(visibilidad.funciones, "activa", lambda: False)
    assert visibilidad.puede_consultar_ficha(usuario)
    assert not visibilidad.puede_consultar_ficha(usuario, revelar=True)
    permisos = {"clientes.consultar", "cuentas.consultar"}
    monkeypatch.setattr(visibilidad.funciones, "activa", lambda: True)
    monkeypatch.setattr(
        visibilidad.funciones, "efectivos", lambda _: Mock(funciones=permisos)
    )
    assert not visibilidad.puede_consultar_ficha(usuario)
    permisos.add("cuentas.verSaldo")
    assert visibilidad.puede_consultar_ficha(usuario)
    assert not visibilidad.puede_consultar_ficha(usuario, revelar=True)
    permisos.add("clientes.verSensible")
    assert visibilidad.puede_consultar_ficha(usuario, revelar=True)


def test_sin_entidad_no_consulta():
    conn = Mock()
    with pytest.raises(HTTPException) as exc:
        ficha._contexto(conn, Mock(), 1)
    assert exc.value.status_code == 403
    conn.scalar.assert_not_called()


@pytest.mark.parametrize(
    "campo,indice",
    [("identificacion", 0), ("numeroCuenta", None), ("numeroCuenta", -1)],
)
def test_revelacion_selectiva(campo, indice):
    with pytest.raises(ValidationError):
        ficha.CampoFicha(id_atencion=uuid4(), campo=campo, indice=indice)


def test_contrato_http_sin_cache_ni_filtros_en_url(monkeypatch):
    # REQ asvs 14.2.1, REQ asvs 14.2.2
    from app.modules.caja.router import router
    from tests.caja_contexto import crear_contexto

    ctx = crear_contexto(monkeypatch, router)
    ruta = "/api/v1/caja/ficha-socio/consulta"
    cuerpo = {"cedula": "1234567890"}
    respuesta = ficha.FichaSocio(
        id_atencion=uuid4(),
        nombre="Ejemplo",
        identificacion="******7890",
        cuentas=[],
        alertas=[],
        foto_png="foto",
        firma_png="firma",
    )
    consulta = Mock(return_value=respuesta)
    monkeypatch.setattr(ficha, "consultar", consulta)
    assert ctx.cliente.post(ruta + "?cedula=1234567890", json=cuerpo).status_code in (
        400,
        422,
    )
    consulta.assert_not_called()
    r = ctx.cliente.post(ruta, json=cuerpo)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json() == respuesta.model_dump(mode="json", by_alias=True)
    assert "1234567890" not in r.text
