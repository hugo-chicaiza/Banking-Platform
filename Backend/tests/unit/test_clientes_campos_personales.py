from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

from app.core.database.entidad import Entidad, en_entidad
from app.core.security import mfa
from app.modules.clientes import campos_cliente as api
from app.modules.parametros.campos_adicionales import Campo
from app.modules.parametros.campos_valores import CamposEntrada, Vinculo
from tests.sesion import usuario_con_roles

ASESOR = frozenset({"ASESOR"})
REGLA = Campo("referencia", "TEXTO", True, ASESOR, ASESOR)
PERSONAL = Vinculo(17, "Referencia", REGLA, None)
REQUEST = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})


@pytest.fixture
def entorno(monkeypatch):
    conn = Mock()
    conn.begin.side_effect = nullcontext
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        IdAgenciaRegistro="001", Estado="Activo"
    )
    cargar = Mock(return_value=[PERSONAL])
    monkeypatch.setattr(api, "cargar_campos", cargar)
    monkeypatch.setattr(api.campos_personales, "cargar_campos", cargar)
    auditar = Mock()
    monkeypatch.setattr("app.core.security.audit.registrar", auditar)
    monkeypatch.setattr(api.funciones, "activa", lambda: False)
    with en_entidad(Entidad(41)):
        yield conn, cargar, auditar


def test_metadatos_solicitan_solo_definiciones_y_ocultan_rol(entorno):
    conn, cargar, _ = entorno
    respuesta = Response()
    metadatos = api.consultar_personales(
        5, usuario_con_roles("ASESOR"), conn, respuesta
    )
    assert [(c.clave, c.valor, c.obligatorio, c.editable) for c in metadatos] == [
        ("referencia", None, True, True)
    ]
    assert respuesta.headers["cache-control"] == "no-store"
    assert cargar.call_args.kwargs == {"solo_personales": True, "leer_valores": False}
    assert (
        api.consultar_personales(5, usuario_con_roles("SUPERVISOR"), conn, Response())
        == []
    )


def test_permiso_efectivo_para_ver_y_editar(entorno, monkeypatch):
    conn, _, _ = entorno
    monkeypatch.setattr(api.funciones, "activa", lambda: True)
    permisos = SimpleNamespace(funciones=["clientes.verSensible"])
    monkeypatch.setattr(api.funciones, "efectivos", lambda _: permisos)
    asesor = usuario_con_roles("ASESOR")
    assert not api.consultar_personales(5, asesor, conn, Response())[0].editable
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        api.guardar_personales(5, CamposEntrada(valores={}), REQUEST, asesor, conn)
    permisos.funciones.clear()
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        api.consultar_personales(5, asesor, conn, Response())


def test_desafio_no_se_emite_para_un_campo_no_visible(entorno, monkeypatch):
    conn, _, _ = entorno
    pedir = Mock(return_value=mfa.Desafio("reto", "firma", "2027-01-01T00:00:00+00:00"))
    monkeypatch.setattr(mfa, "pedir_desafio", pedir)
    solicitud = api.CampoPersonal(clave="referencia")
    with pytest.raises(HTTPException, match="CAMPO_NO_DISPONIBLE"):
        api.desafiar_personal(
            5, solicitud, usuario_con_roles("SUPERVISOR"), conn, Response()
        )
    pedir.assert_not_called()
    asesor = usuario_con_roles("ASESOR")
    desafio = api.desafiar_personal(5, solicitud, asesor, conn, Response())
    assert desafio.requiere_codigo is True
    pedir.assert_called_once_with(
        asesor, "clientes.campos_personales.revelar", "entidad:41|cliente:5|campo:17"
    )


def test_verifica_mfa_antes_de_leer_y_audita_sin_valor(entorno, monkeypatch):
    conn, cargar, auditor = entorno
    verificar = Mock(return_value=False)
    monkeypatch.setattr(mfa, "verificar", verificar)
    asesor = usuario_con_roles("ASESOR")
    solicitud = api.RevelacionPersonal(
        clave="referencia",
        id_desafio="reto",
        codigo="123456",
        comprobante="1700000000." + "x" * 23,
    )
    with pytest.raises(HTTPException, match="MFA_INVALIDO"):
        api.revelar_personal(5, solicitud, REQUEST, asesor, conn, Response())
    assert cargar.call_count == 1 and cargar.call_args.kwargs["leer_valores"] is False
    assert auditor.call_args.args[0].resultado == "Fallido"
    verificar.return_value = True
    cargar.side_effect = [
        [PERSONAL],
        [Vinculo(17, "Referencia", REGLA, "dato reservado")],
    ]
    confirmar = Mock()
    monkeypatch.setattr("app.core.security.operador.encolar_evento", confirmar)
    response = Response()
    resultado = api.revelar_personal(5, solicitud, REQUEST, asesor, conn, response)
    assert resultado.valor == "dato reservado"
    assert cargar.call_args.kwargs["id_campo"] == PERSONAL.id_campo
    assert response.headers["cache-control"] == "no-store"
    assert confirmar.call_args.kwargs["cambios"] == {"idCampo": 17}
    assert confirmar.call_args.kwargs["codigo"] == "CLI_DATO_REVELADO"
    assert "dato reservado" not in str(confirmar.call_args.kwargs)


def test_guardado_responde_sin_valores_y_oculta_detalles_sql(entorno, monkeypatch):
    conn, _, auditor = entorno
    guardar = Mock(return_value=["referencia"])
    monkeypatch.setattr(api.campos_personales, "guardar_valores", guardar)
    confirmar = Mock()
    monkeypatch.setattr("app.core.security.operador.encolar_evento", confirmar)
    entrada = CamposEntrada(valores={"referencia": "dato reservado"})
    asesor = usuario_con_roles("ASESOR")
    resultado = api.guardar_personales(5, entrada, REQUEST, asesor, conn)
    assert resultado.status_code == 204 and not resultado.body
    assert confirmar.call_args.kwargs["cambios"] == {
        "ambito": "CLIENTE",
        "claves": ["referencia"],
    }
    guardar.side_effect = SQLAlchemyError("dato reservado")
    with pytest.raises(HTTPException, match="CAMPOS_NO_DISPONIBLES"):
        api.guardar_personales(5, entrada, REQUEST, asesor, conn)
    assert "dato reservado" not in auditor.call_args.args[0].descripcion
