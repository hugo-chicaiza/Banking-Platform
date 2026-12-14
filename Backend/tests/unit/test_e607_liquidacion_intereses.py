from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.main import app
from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas import cierre
from app.modules.cuentas import liquidacion_intereses as servicio
from app.modules.seguridad.funciones_catalogo import funcion_api

OBJETIVO = Objetivo("Cuenta", "501", "001")
FECHA = date(2026, 12, 4)
CONTENIDO = {
    "fechaCorte": "2026-12-03",
    "bruto": "1.25",
    "retencion": "0.03",
    "neto": "1.22",
}


def test_liquidacion_reutiliza_permiso_y_exige_ruta_controlada():
    operacion = servicio.OPERACION
    assert operacion.permiso_aprobacion == cierre.PERMISO_APROBACION
    assert operacion.roles_ejecucion == cierre.ROLES
    assert not operacion.solicitud_directa
    assert not operacion.solicitud_unica
    assert not cierre.OPERACION.solicitud_unica
    assert cierre.CODIGO in operacion.codigos_excluyentes
    assert servicio.CODIGO in cierre.OPERACION.codigos_excluyentes
    ruta = "/api/v1/cuentas/{idCuenta}/cierre/liquidacion-intereses"
    assert (
        app.openapi()["paths"][ruta]["post"]["operationId"]
        == "CTACierreLiquidacionIntereses"
    )
    assert (
        funcion_api("POST", ruta.replace("{idCuenta}", "501"))
        == "cuentas.cierre.solicitar"
    )


def _preparar_aplicacion(monkeypatch, bruto: str):
    conn = Mock(spec=Connection)
    revisar = Mock(return_value=(FECHA, {41: Decimal(bruto)}))
    monetaria = Mock()
    monkeypatch.setattr(cierre, "aprobador", Mock(return_value=99))
    monkeypatch.setattr(cierre, "_cuenta", Mock())
    monkeypatch.setattr(servicio, "_liquidacion", revisar)
    monkeypatch.setattr(
        servicio,
        "obtener_fecha_contable_actual",
        lambda _: {"fecha": FECHA, "id_fecha_contable": 8},
    )
    monkeypatch.setattr(servicio.repo, "cuenta", Mock())
    monkeypatch.setattr(servicio.pago, "retencion_para", lambda *args: Decimal("0.03"))
    monkeypatch.setattr(servicio.pago, "capitalizar", monetaria)
    return conn, revisar, monetaria


def test_liquidacion_revalida_invariantes_y_capitaliza_como_el_aprobador(monkeypatch):
    conn, revisar, monetaria = _preparar_aplicacion(monkeypatch, "1.25")
    servicio.LiquidacionIntereses().aplicar(conn, OBJETIVO, CONTENIDO, "asesor", 17)

    assert isinstance(cierre.aprobador, Mock)
    cierre.aprobador.assert_called_once_with(OBJETIVO, 17, servicio.CODIGO)
    assert isinstance(cierre._cuenta, Mock)
    cierre._cuenta.assert_called_once_with(conn, 501, "001", bloquear=True)
    revisar.assert_called_once_with(conn, OBJETIVO, excluir=17)
    assert monetaria.call_args.args[5:8] == (99, None, {41: Decimal("1.25")})
    assert monetaria.call_args.kwargs["retencion_aprobada"] == Decimal("0.03")


def test_liquidacion_rechaza_importes_modificados_despues_de_solicitar(monkeypatch):
    conn, _, monetaria = _preparar_aplicacion(monkeypatch, "1.26")
    with pytest.raises(HTTPException, match="409"):
        servicio.LiquidacionIntereses().aplicar(conn, OBJETIVO, CONTENIDO, "asesor", 17)
    monetaria.assert_not_called()
