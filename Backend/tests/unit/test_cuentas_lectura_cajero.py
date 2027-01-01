"""El cajero consulta las cuentas de toda su cooperativa; operar sigue por agencia."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Response

from app.core.security import operador
from app.core.security.auth import Usuario
from app.core.security.operador import (
    agencia_de_consulta,
    agencia_de_lectura_de_cuentas,
)
from app.modules.cuentas import router


def _usuario(*roles: str, agencia: str | None = "001") -> Usuario:
    return Usuario("u", "s", None, "", "", roles, (), agencia, 7)


def test_cajero_lee_todas_las_agencias():
    cajero = _usuario("CAJERO")
    assert agencia_de_lectura_de_cuentas(cajero, None) is None
    assert agencia_de_lectura_de_cuentas(cajero, "002") == "002"


def test_cajero_sin_agencia_no_lee():
    with pytest.raises(HTTPException) as exc:
        agencia_de_lectura_de_cuentas(_usuario("CAJERO", agencia=None), None)
    assert exc.value.status_code == 403


def test_los_demas_y_las_operaciones_siguen_limitados():
    asesor = _usuario("ASESOR")
    assert agencia_de_lectura_de_cuentas(asesor, None) == "001"
    with pytest.raises(HTTPException):
        agencia_de_lectura_de_cuentas(asesor, "002")
    with pytest.raises(HTTPException):
        agencia_de_consulta(_usuario("CAJERO"), "002")


@pytest.mark.parametrize("consulta", ["listar_autorizados", "listar_eventos"])
def test_cajero_ve_autorizados_y_eventos_de_otra_agencia(monkeypatch, consulta):
    monkeypatch.setattr(
        router.service, "obtener_cuenta", lambda *_: SimpleNamespace(id_agencia="002")
    )
    servicio = Mock(return_value=[])
    monkeypatch.setattr(router.service, consulta, servicio)
    eventos = []
    monkeypatch.setattr(operador.audit, "registrar", eventos.append)
    conn, request = Mock(), SimpleNamespace(scope={"type": "http", "headers": []})
    getattr(router, consulta)(5, _usuario("CAJERO"), conn, request, Response())
    servicio.assert_called_once_with(conn, 5, "002")
    getattr(router, consulta)(5, _usuario("ASESOR"), conn, request, Response())
    servicio.assert_called_with(conn, 5, "001")
    assert [(e.accion, e.id_registro) for e in eventos] == [("CTA_CONSULTA", "5")] * 2


def test_auditoria_de_busqueda_sin_numeros_en_claro():
    detalle = router._filtros_auditados(
        idCliente=12, estado=None, numeroCuenta="00000501", numeroAnterior="OLD-9"
    )
    assert detalle == "idCliente=12 numeroCuenta=si numeroAnterior=si"
