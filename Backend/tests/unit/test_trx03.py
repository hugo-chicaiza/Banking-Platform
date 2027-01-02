"""Pruebas unitarias del reverso de transacciones TRX-03."""

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import repository as caja_repo
from app.modules.creditos import pagos as pagos_credito
from app.modules.transacciones import repository as repo
from app.modules.transacciones import reversos
from app.modules.transacciones.router import router
from app.modules.transacciones.schemas import Transaccion
from tests.caja_contexto import (
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
)

BASE = "/api/v1/transacciones"
ID_ORIGINAL = 2001
ID_REVERSO = 2002
MONTO = Decimal("40.00")
FECHA = 20261104


def crear_fila_original(**cambios: Any) -> dict[str, Any]:
    """Genera una transacción normal con valores controlados."""
    fila = {
        "IdTransaccion": ID_ORIGINAL,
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
        "IdJornadaCaja": 55,
        "IdTransaccionRelacionada": None,
        "Monto": MONTO,
        "CodigoRespuesta": "00",
        "Estado": "Completada",
        "IdFechaContable": FECHA,
        "FechaHoraSistema": datetime(2026, 11, 4, 10, 15),
        "CreadoPor": 7,
        "NumeroAutorizacion": None,
        "AgenciaOperacion": "001",
    }
    return {**fila, **cambios}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(
        monkeypatch,
        router,
        repo,
        roles=("SUPERVISOR",),
        id_interno=ID_SUPERVISOR,
    )


def preparar_reverso(ctx: Contexto, original: dict[str, Any] | None = None) -> Mock:
    from app.modules.transacciones import router as rutas

    ctx.monkeypatch.setattr(rutas, "requiere_funcion", lambda _: lambda *_: None)
    ctx.monkeypatch.setattr(reversos, "exigir_control_denominaciones", lambda *_: None)
    ctx.monkeypatch.setattr(reversos, "_validar_efectivo_fisico", lambda *args: None)
    ctx.monkeypatch.setattr(
        aprobaciones,
        "actual",
        lambda usuario: Actor(
            usuario.id_usuario,
            "org_qa",
            None,
            ID_SUPERVISOR,
            usuario.roles,
            frozenset({"trx-reversar"}),
            ("001",),
        ),
    )

    def solicitar(
        actor, codigo, objetivo, contenido, hoy, contexto, *, conexion_objetivo
    ):
        Servicio.puede_solicitar(actor, reversos.OPERACION, objetivo)
        reversos.OPERACION.manejador.preparar(
            conexion_objetivo, objetivo, contenido, hoy
        )
        return 901

    cola = Mock()
    cola.solicitar.side_effect = solicitar
    ctx.monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    ctx.monkeypatch.setattr(reversos, "cobros_de", Mock(return_value=[]))
    ctx.fake(
        "obtener_transaccion", crear_fila_original() if original is None else original
    )
    ctx.fake("existe_reverso", False)
    ctx.fake(
        "movimientos_de_transaccion",
        [
            {"IdCuenta": 501, "TipoMovimiento": "D", "RolCuenta": None, "Monto": MONTO},
        ],
    )
    ctx.fake(
        "obtener_cuenta",
        {"Saldo": Decimal(100), "SaldoRetenido": Decimal(0), "Estado": "Activa"},
    )
    ctx.fake("movimiento_caja_de_transaccion", {"Monto": MONTO, "Naturaleza": "E"})
    for metodo in (
        "insertar_transaccion",
        "aplicar_movimiento_cuenta",
        "insertar_movimiento_caja",
    ):
        ctx.fake(metodo, AssertionError("La solicitud no escribe movimientos"))
    ctx.fake("jornada_abierta_de_usuario", {**JORNADA, "Estado": "ABIERTA"}, caja_repo)
    ctx.fake("obtener_cuadre_de_jornada", None, caja_repo)
    ctx.fake("dotacion_inicial_registrada", True, caja_repo)
    ctx.fake("id_fecha_contable", FECHA, caja_repo)
    ctx.fake("calcular_totales", TOTALES, caja_repo)
    return cola


def solicitar_reverso(
    ctx: Contexto,
    motivo: str = "Solicitud",
    cuerpo: dict[str, Any] | None = None,
) -> Any:
    """Envía una solicitud al endpoint TRX-03."""
    datos = {"motivo": motivo} if cuerpo is None else cuerpo

    return ctx.cliente.post(
        f"{BASE}/{ID_ORIGINAL}/reverso",
        json=datos,
    )


@pytest.mark.parametrize("rol", ["CAJERO", "SUPERVISOR"])
def test_trx03_solicita_sin_ejecutar(ctx: Contexto, rol: str) -> None:
    ctx.como(rol, id_interno=ID_SUPERVISOR)
    cola = preparar_reverso(ctx)
    r = solicitar_reverso(ctx)
    assert r.status_code == 202, r.text
    assert r.json() == {
        "idSolicitud": 901,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    cola.solicitar.assert_called_once()
    assert not ctx.llamadas["insertar_transaccion"]


@pytest.mark.parametrize("rol", ["AUDITOR", "CONTADOR"])
def test_trx03_roles_no_autorizados(ctx: Contexto, rol: str) -> None:
    ctx.como(rol, id_interno=ID_SUPERVISOR)
    cola = preparar_reverso(ctx)
    assert solicitar_reverso(ctx).status_code == 403
    cola.solicitar.assert_not_called()


def test_trx03_sin_configuracion_404(ctx: Contexto) -> None:
    """Con la bandera sin configurar, ventanilla no crea la solicitud."""
    ctx.conn.execute.return_value.mappings.return_value.first.return_value = None
    cola = Mock()
    ctx.monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    respuesta = solicitar_reverso(ctx)

    assert respuesta.status_code == 404
    assert code(respuesta) == "FUNCION_NO_DISPONIBLE"
    cola.solicitar.assert_not_called()


def preparar_pago_credito(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> tuple[Mock, Mock]:
    ctx.conn.execute.return_value.scalar_one_or_none.side_effect = [
        "Pago_Credito",
        9,
    ]
    resolver_credito = Mock(return_value=8001)
    ejecutar_reverso = Mock(return_value=Transaccion(id_transaccion=ID_REVERSO))
    monkeypatch.setattr(pagos_credito, "credito_de_transaccion", resolver_credito)
    monkeypatch.setattr(pagos_credito, "reversar_pago", ejecutar_reverso)
    return resolver_credito, ejecutar_reverso


def test_trx03_de_pago_credito_reutiliza_reverso_supervisado(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver_credito, ejecutar_reverso = preparar_pago_credito(ctx, monkeypatch)

    respuesta = solicitar_reverso(ctx, motivo="Corrección supervisada")

    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["idTransaccion"] == ID_REVERSO
    resolver_credito.assert_called_once_with(ctx.conn, ID_ORIGINAL)
    ejecutar_reverso.assert_called_once()
    argumentos = ejecutar_reverso.call_args.kwargs
    assert argumentos["id_credito"] == 8001
    assert argumentos["id_transaccion"] == ID_ORIGINAL
    assert argumentos["motivo"] == "Corrección supervisada"
    assert argumentos["canal"] == 9


def test_trx03_pago_credito_conserva_motivo_de_500(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, ejecutar_reverso = preparar_pago_credito(ctx, monkeypatch)
    assert solicitar_reverso(ctx, motivo="x" * 500).status_code == 201
    assert ejecutar_reverso.call_args.kwargs["motivo"] == "x" * 500


@pytest.mark.parametrize(
    "cuerpo", [{"motivo": "x" * 501}, {"motivo": "Ok", "desglose": []}]
)
def test_trx03_pago_credito_valida_como_e9(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch, cuerpo: dict[str, Any]
) -> None:
    _, ejecutar_reverso = preparar_pago_credito(ctx, monkeypatch)
    respuesta = solicitar_reverso(ctx, cuerpo=cuerpo)
    assert (respuesta.status_code, code(respuesta)) == (400, "DATOS_INVALIDOS")
    ejecutar_reverso.assert_not_called()


def test_trx03_pago_credito_solo_supervisor(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El cajero puede solicitar reversos de ventanilla, no el del pago de crédito."""
    ctx.como("CAJERO", id_interno=ID_SUPERVISOR)
    _, ejecutar_reverso = preparar_pago_credito(ctx, monkeypatch)
    assert solicitar_reverso(ctx).status_code == 403
    ejecutar_reverso.assert_not_called()


def test_trx03_transaccion_ya_reversada(ctx: Contexto) -> None:
    preparar_reverso(ctx, crear_fila_original(Estado="Reversada"))
    r = solicitar_reverso(ctx)
    assert (r.status_code, code(r)) == (409, "YA_REVERSADA")


@pytest.mark.parametrize("incorrecta", [False, True])
def test_reverso_transferencia_valida_ambos_movimientos(
    ctx: Contexto, incorrecta: bool
) -> None:
    preparar_reverso(
        ctx,
        crear_fila_original(
            TipoTransaccion="Transferencia_Enviada", IdCuentaDestino=502
        ),
    )
    ctx.fake("movimiento_caja_de_transaccion", None)
    ctx.fake(
        "movimientos_de_transaccion",
        [
            {"IdCuenta": 501, "TipoMovimiento": "D", "Monto": MONTO},
            {
                "IdCuenta": 502 if not incorrecta else 503,
                "TipoMovimiento": "C",
                "Monto": MONTO,
            },
        ],
    )
    solicitud = solicitar_reverso(ctx)
    assert solicitud.status_code == (409 if incorrecta else 202), solicitud.text
    if incorrecta:
        assert code(solicitud) == "TRANSACCION_INCONSISTENTE"
    else:
        assert ctx.llamadas["obtener_cuenta"][-2:] == [(501,), (502,)]


@pytest.mark.parametrize("tipo", ["Redencion_Certificado", "Cobro_Comision"])
def test_trx03_tipos_sin_productor_se_rechazan(ctx: Contexto, tipo: str) -> None:
    """La redención pagada queda fuera de #405."""
    preparar_reverso(ctx, crear_fila_original(TipoTransaccion=tipo))
    r = solicitar_reverso(ctx)
    assert (r.status_code, code(r)) == (409, "REVERSO_NO_SOPORTADO")


@pytest.mark.parametrize("liquidada", [False, True])
def test_reverso_de_aporte_sigue_el_camino_del_deposito(
    ctx: Contexto, liquidada: bool
) -> None:
    """E7-10: el aporte devuelve efectivo y debita la cuenta de certificados."""
    preparar_reverso(ctx, crear_fila_original(TipoTransaccion="Aporte_Certificado"))
    ctx.monkeypatch.setattr(reversos, "_redencion_aprobada", lambda *_: liquidada)
    ctx.fake("movimiento_caja_de_transaccion", {"Monto": MONTO, "Naturaleza": "I"})
    ctx.fake(
        "movimientos_de_transaccion",
        [{"IdCuenta": 501, "TipoMovimiento": "C", "RolCuenta": None, "Monto": MONTO}],
    )
    r = solicitar_reverso(ctx)
    if liquidada:
        assert (r.status_code, code(r)) == (409, "REVERSO_NO_SOPORTADO")
    else:
        assert r.status_code == 202, r.text


def test_trx03_otra_agencia_no_revela_la_operacion(ctx: Contexto) -> None:
    preparar_reverso(ctx, crear_fila_original(AgenciaOperacion="002"))
    assert solicitar_reverso(ctx).status_code == 404


def test_trx03_bandera_activa_no_elude_inventario(ctx: Contexto) -> None:
    gate = reversos.exigir_control_denominaciones
    cola = preparar_reverso(ctx)
    ctx.monkeypatch.setattr(reversos, "exigir_control_denominaciones", gate)
    r = solicitar_reverso(ctx)
    assert (r.status_code, code(r)) == (503, "INVENTARIO_DENOMINACIONES_PENDIENTE")
    cola.solicitar.assert_not_called()


def test_trx03_exige_jornada_del_solicitante(ctx: Contexto) -> None:
    preparar_reverso(ctx)
    ctx.fake("jornada_abierta_de_usuario", None, caja_repo)
    r = solicitar_reverso(ctx)
    assert (r.status_code, code(r)) == (409, "JORNADA_REQUERIDA")


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"motivo": "  "},
        {"motivo": "x" * 301},
        {"motivo": "Ok", "idSolicitante": 4},
    ],
)
def test_trx03_validacion_400(ctx: Contexto, cuerpo: dict[str, Any]) -> None:
    cola = preparar_reverso(ctx)
    assert solicitar_reverso(ctx, cuerpo=cuerpo).status_code == 400
    cola.solicitar.assert_not_called()


def _transferencia(ctx: Contexto) -> None:
    preparar_reverso(
        ctx,
        crear_fila_original(
            TipoTransaccion="Transferencia_Enviada", IdCuentaDestino=502
        ),
    )


@pytest.mark.parametrize(
    ("ajuste", "esperado"),
    [
        (lambda ctx: ctx.fake("existe_reverso", True), (409, "YA_REVERSADA")),
        (
            lambda ctx: preparar_reverso(
                ctx, crear_fila_original(TipoOperacion="Reverso")
            ),
            (409, "TRANSACCION_NO_REVERSABLE"),
        ),
        (
            lambda ctx: setattr(ctx.conn.scalar, "return_value", 1),
            (409, "REVERSO_NO_SOPORTADO"),
        ),
        (
            lambda ctx: ctx.fake("obtener_cuadre_de_jornada", {"Id": 1}, caja_repo),
            (409, "JORNADA_REQUERIDA"),
        ),
        (
            lambda ctx: ctx.fake("dotacion_inicial_registrada", False, caja_repo),
            (409, "JORNADA_REQUERIDA"),
        ),
        (
            lambda ctx: ctx.fake(
                "exigir_jornada_en_dia_contable",
                problema(409, "DIA_CERRADO", "Día cerrado."),
                caja_repo,
            ),
            (409, "DIA_CERRADO"),
        ),
        (
            lambda ctx: ctx.fake("movimientos_de_transaccion", []),
            (409, "TRANSACCION_INCONSISTENTE"),
        ),
        (
            lambda ctx: ctx.fake("movimiento_caja_de_transaccion", None),
            (409, "TRANSACCION_INCONSISTENTE"),
        ),
        (
            lambda ctx: ctx.fake(
                "movimiento_caja_de_transaccion",
                {"Monto": MONTO + 1, "Naturaleza": "E"},
            ),
            (409, "TRANSACCION_INCONSISTENTE"),
        ),
        (_transferencia, (409, "TRANSACCION_INCONSISTENTE")),
    ],
)
def test_trx03_solicitud_valida_la_operacion(
    ctx: Contexto, ajuste: Any, esperado: tuple[int, str]
) -> None:
    preparar_reverso(ctx)
    ajuste(ctx)
    r = solicitar_reverso(ctx)
    assert (r.status_code, code(r)) == esperado, r.text
    assert not ctx.llamadas.get("insertar_transaccion")


def test_trx03_transferencia_no_admite_piezas(ctx: Contexto) -> None:
    _transferencia(ctx)
    ctx.fake("movimiento_caja_de_transaccion", None)
    r = solicitar_reverso(
        ctx,
        cuerpo={"motivo": "Ok", "desglose": [{"idDenominacion": 1, "cantidad": 1}]},
    )
    assert (r.status_code, code(r)) == (422, "REVERSO_TRANSFERENCIA_SIN_EFECTIVO")


COBRO = {
    "IdTransaccion": 3001,
    "TipoTransaccion": "Cobro_Comision",
    "TipoOperacion": "Normal",
    "Estado": "Completada",
    "IdTransaccionRelacionada": ID_ORIGINAL,
    "IdCuenta": 501,
    "AgenciaOperacion": "001",
    "IdJornadaCaja": None,
    "Monto": Decimal("2.20"),
}


def preparar_cobros(
    ctx: Contexto,
    filas: list[dict[str, Any]],
    cobro: dict[str, Any] | None,
    movimientos: list[dict[str, Any]] | None = None,
) -> None:
    ctx.conn.execute.return_value.mappings.return_value.all.return_value = filas
    ctx.fake("obtener_transaccion", cobro)
    ctx.fake("existe_reverso", False)
    ctx.fake(
        "movimientos_de_transaccion",
        [{"IdCuenta": 501, "TipoMovimiento": "D", "Monto": Decimal("2.20")}]
        if movimientos is None
        else movimientos,
    )


def test_cobros_trazables_se_devuelven_con_su_impuesto(ctx: Contexto) -> None:
    """E7-05: el monto aplicado ya incluye el impuesto; se devuelve tal cual."""
    preparar_cobros(
        ctx, [{"IdTransaccionCobro": 3001, "MontoAplicado": Decimal("2.20")}], COBRO
    )
    assert reversos.cobros_de(ctx.conn, crear_fila_original()) == [COBRO]


@pytest.mark.parametrize(
    ("fila", "cobro", "movimientos"),
    [
        ({"IdTransaccionCobro": None, "MontoAplicado": Decimal(2)}, COBRO, None),
        ({"IdTransaccionCobro": 3001, "MontoAplicado": Decimal(2)}, None, None),
        (
            {"IdTransaccionCobro": 3001, "MontoAplicado": Decimal("2.20")},
            {**COBRO, "TipoTransaccion": "Retiro"},
            None,
        ),
        # El monto aplicado no coincide con el cobro (p. ej. sin su impuesto)
        ({"IdTransaccionCobro": 3001, "MontoAplicado": Decimal(2)}, COBRO, None),
        (
            {"IdTransaccionCobro": 3001, "MontoAplicado": Decimal("2.20")},
            COBRO,
            [{"IdCuenta": 501, "TipoMovimiento": "C", "Monto": Decimal("2.20")}],
        ),
    ],
)
def test_cobros_sin_trazabilidad_no_se_reversan(
    ctx: Contexto,
    fila: dict[str, Any],
    cobro: dict[str, Any] | None,
    movimientos: list[dict[str, Any]] | None,
) -> None:
    preparar_cobros(ctx, [fila], cobro, movimientos)
    with pytest.raises(HTTPException, match="COMISION_SIN_TRAZABILIDAD"):
        reversos.cobros_de(ctx.conn, crear_fila_original())


def test_main_tiene_las_operaciones_de_transacciones() -> None:
    """Comprueba que las operaciones TRX estén registradas."""
    from app.main import app

    operaciones = {
        operacion.get("operationId")
        for ruta, metodos in app.openapi()["paths"].items()
        if ruta.startswith(BASE)
        for operacion in metodos.values()
    }

    assert operaciones == {
        "TRX01",
        "TRX02",
        "TRX03",
        "TRXCOMPROBANTE",
        "TRXREVERSOVISTAPREVIA",
        "TRXCOMPROBANTEENVIOSIMULADO",
        "TRXCOMPROBANTEVERIFICAR",
        "TRXMOTIVOSREVERSO",
    }


@pytest.mark.parametrize("faltante", ["desde", "hasta"])
def test_trx01_exige_rango(ctx: Contexto, faltante: str) -> None:
    fechas = {"desde": "2026-11-01", "hasta": "2026-11-04"}
    fechas.pop(faltante)
    assert ctx.cliente.get(BASE, params=fechas).status_code == 400


def test_trx01_ventana_y_agencia_operativa(ctx: Contexto) -> None:
    consulta = Mock(return_value=([], 0))
    ctx.fake("listar_transacciones", consulta)
    fechas = {"desde": "2026-11-01", "hasta": "2026-11-04"}
    assert (
        ctx.cliente.get(BASE, params={**fechas, "idAgencia": "002"}).status_code == 403
    )
    assert (
        ctx.cliente.get(BASE, params={**fechas, "hasta": "2026-10-31"}).status_code
        == 400
    )
    consulta.assert_not_called()

    assert ctx.cliente.get(BASE, params=fechas).status_code == 200
    filtros = consulta.call_args.args[1]
    assert filtros["alcance"] == "001"
    assert filtros["desde"] == datetime(2026, 11, 1)
    assert filtros["hasta"] == datetime(2026, 11, 5)
