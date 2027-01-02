"""TRX-02 y E7-12: pruebas del detalle de transacciones."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.modules.aprobaciones import router as aprobaciones
from app.modules.transacciones import detalle
from app.modules.transacciones import repository as repo
from app.modules.transacciones.router import router
from tests.caja_contexto import (
    ID_SUPERVISOR,
    Contexto,
    code,
    crear_contexto,
    usuario,
)

BASE = "/api/v1/transacciones"
DETALLE_VACIO: dict[str, Any] = {
    "movimientos_cuenta": [],
    "movimientos_caja": [],
    "comisiones": [],
    "asientos": [],
}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Contexto:
    return crear_contexto(
        monkeypatch,
        router,
        repo,
        roles=("SUPERVISOR",),
        id_interno=ID_SUPERVISOR,
    )


@pytest.fixture
def transaccion() -> dict[str, Any]:
    """Datos válidos para verificar la consulta de detalle."""
    return {
        "IdTransaccion": 2001,
        "NumeroComprobante": "COMP-001",
        "RegistroUnico": "ATM000000002",
        "MTI": "0200",
        "STAN": "000001",
        "RRN": "000000000001",
        "TipoOperacion": "Normal",
        "TipoTransaccion": "Retiro",
        "IdCuenta": 501,
        "IdCuentaDestino": None,
        "IdTarjeta": None,
        "IdCanal": 4,
        "IdTerminal": None,
        "IdAgencia": "001",
        "IdJornadaCaja": None,
        "IdTransaccionRelacionada": None,
        "Monto": "40.00",
        "CodigoRespuesta": "00",
        "Estado": "Completada",
        "IdFechaContable": 20261104,
        "FechaHoraSistema": "2026-11-04T10:15:00",
        "CreadoPor": 7,
        "NumeroAutorizacion": None,
        "AgenciaOperacion": "001",
    }


def test_trx02_detalle(
    ctx: Contexto,
    transaccion: dict[str, Any],
) -> None:
    ctx.fake("obtener_transaccion", transaccion)
    ctx.fake("consultar", DETALLE_VACIO, detalle)

    respuesta = ctx.cliente.get(f"{BASE}/2001")

    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["idTransaccion"] == 2001
    assert datos["monto"] == 40.0
    assert datos["fechaHoraSistema"] == "2026-11-04T10:15:00-05:00"
    assert datos["movimientosCuenta"] == []
    assert datos["impresiones"] is None
    assert "agenciaOperacion" not in datos


def _conexion(respuestas: dict[str, list[dict[str, Any]]], tabla: bool) -> MagicMock:
    """Responde según la primera clave contenida en el SQL."""

    def ejecutar(sql: Any, _parametros: Any = None) -> MagicMock:
        consulta = " ".join(str(sql).split())
        filas = next((f for k, f in respuestas.items() if k in consulta), [])
        resultado = MagicMock()
        resultado.mappings.return_value = filas
        if "OBJECT_ID" in consulta:
            resultado.scalar_one.return_value = 1 if tabla else None
        else:
            resultado.scalar_one.return_value = 3
        return resultado

    conn = MagicMock()
    conn.execute.side_effect = ejecutar
    return conn


PROPIA = "SELECT t.IdSolicitud, t.MotivoReverso"


def test_detalle_completo_no_expone_documento_ni_saldos() -> None:
    conn = _conexion(
        {
            PROPIA: [{"IdSolicitud": None, "MotivoReverso": None, "FechaValor": None}],
            "Cuentas.MovimientoTransaccion": [
                {
                    "IdMovimiento": 1,
                    "IdCuenta": 501,
                    "TipoMovimiento": "D",
                    "RolCuenta": "Origen",
                    "Monto": Decimal("40.00"),
                }
            ],
            "Contabilidad.AsientoContable": [
                {
                    "IdAsientoContable": 8,
                    "NumeroAsiento": "AS-8",
                    "FechaAsiento": date(2026, 11, 4),
                    "Estado": "Mayorizado",
                    "TotalDebito": Decimal("40.00"),
                }
            ],
            "Transacciones.TransaccionPersona": [
                {
                    "Rol": "Tercero",
                    "CodigoTipoDocumento": "CED",
                    "NumeroDocumento": "1712345678",
                    "Nombre": "Persona Prueba",
                    "DocumentoVerificado": True,
                    "DeclaraOrigen": 1,
                }
            ],
            "TipoOperacion = 'Reverso'": [
                {
                    "IdTransaccion": 2002,
                    "NumeroComprobante": "COMP-002",
                    "Estado": "Completada",
                    "FechaHoraSistema": datetime(2026, 11, 4, 11),
                    "MotivoReverso": "Error de digitación",
                    "FechaValor": date(2026, 11, 20),
                }
            ],
        },
        tabla=True,
    )

    datos = detalle.consultar(conn, 2001, None)

    persona = datos["persona"]
    assert persona.documento_enmascarado == "****5678"
    assert "1712345678" not in persona.model_dump_json()
    assert "saldo" not in datos["movimientos_cuenta"][0].model_dump_json().lower()
    assert datos["asientos"][0].numero_asiento == "AS-8"
    assert datos["reverso"].id_transaccion == 2002
    assert (datos["impresiones"].total, datos["impresiones"].reimpresiones) == (3, 2)
    assert datos["aprobacion"] is None


def test_detalle_sin_tabla_de_impresiones() -> None:
    conn = _conexion(
        {PROPIA: [{"IdSolicitud": None, "MotivoReverso": None, "FechaValor": None}]},
        tabla=False,
    )
    datos = detalle.consultar(conn, 2001, None)
    assert datos["impresiones"] is None
    assert datos["persona"] is None
    assert datos["reverso"] is None


@pytest.mark.parametrize("encontrada", [True, False])
def test_detalle_aprobacion(monkeypatch: pytest.MonkeyPatch, encontrada: bool) -> None:
    seguridad = MagicMock()
    seg = seguridad.connect.return_value.__enter__.return_value
    seg.execute.return_value.mappings.return_value.first.return_value = (
        {"Estado": "APROBADA", "NombreSolicitante": "Ana", "NombreResolutor": "Luz"}
        if encontrada
        else None
    )
    monkeypatch.setattr(
        aprobaciones, "servicio", lambda: SimpleNamespace(seguridad=seguridad)
    )
    conn = _conexion(
        {PROPIA: [{"IdSolicitud": 5, "MotivoReverso": None, "FechaValor": None}]},
        tabla=False,
    )

    aprobacion = detalle.consultar(conn, 2001, "org_1")["aprobacion"]

    assert aprobacion.id_solicitud == 5
    assert aprobacion.aprobador == ("Luz" if encontrada else None)
    assert seg.execute.call_args.args[1] == {"id": 5, "org": "org_1"}


@pytest.mark.parametrize(
    ("numero", "esperado"),
    [(None, None), (" ", None), ("1234", "****"), ("12345", "****2345")],
)
def test_documento_enmascarado(numero: str | None, esperado: str | None) -> None:
    assert detalle._documento_enmascarado(numero) == esperado


@pytest.mark.parametrize(
    "otra_agencia",
    [False, True],
)
def test_trx02_inexistente_o_de_otra_agencia_404(
    ctx: Contexto,
    transaccion: dict[str, Any],
    otra_agencia: bool,
) -> None:
    fila = {**transaccion, "AgenciaOperacion": "002"} if otra_agencia else None

    ctx.fake("obtener_transaccion", fila)

    respuesta = ctx.cliente.get(f"{BASE}/2001")

    assert respuesta.status_code == 404
    assert code(respuesta) == "TRANSACCION_NO_ENCONTRADA"


def test_trx02_contador_ve_otra_agencia(
    ctx: Contexto,
    transaccion: dict[str, Any],
) -> None:
    ctx.usuario = replace(usuario("CONTADOR"), id_agencias=("001", "002"))

    transaccion["AgenciaOperacion"] = "002"
    ctx.fake("consultar", DETALLE_VACIO, detalle)
    ctx.fake("obtener_transaccion", transaccion)

    respuesta = ctx.cliente.get(f"{BASE}/2001")

    assert respuesta.status_code == 200


@pytest.mark.parametrize(
    "valor",
    ["0", "abc", "9223372036854775808"],
)
def test_trx02_id_invalido_400(
    ctx: Contexto,
    valor: str,
) -> None:
    respuesta = ctx.cliente.get(f"{BASE}/{valor}")

    assert respuesta.status_code == 400


@pytest.mark.parametrize("migrada", [True, False])
def test_e712_impuesto_de_la_comision(migrada: bool) -> None:
    conn = _conexion(
        {
            "ComisionImpuesto AS i": [
                {
                    "IdComision": 9,
                    "Tratamiento": "GRAVADA",
                    "BaseImponible": Decimal("2.00"),
                    "PorcentajeImpuesto": Decimal(10),
                    "MontoImpuesto": Decimal("0.20"),
                }
            ]
        },
        migrada,
    )
    impuestos = detalle._impuestos(conn, 1)
    assert set(impuestos) == ({9} if migrada else set())
    if migrada:
        assert impuestos[9].monto == Decimal("0.20")
        assert impuestos[9].porcentaje == 10
