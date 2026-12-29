"""`transacciones.service.reversar`: reverso supervisado que usan los créditos (E9).

Ventanilla pasa por la aprobación E7-08 (`test_trx03.py`). Los pagos y desembolsos de
crédito siguen llamando a `reversar` con su `origen_aprobado`, dentro de su transacción.
"""

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.caja import repository as caja_repo
from app.modules.transacciones import repository as repo
from app.modules.transacciones import service
from app.modules.transacciones.dependencias import DatosAsiento, Numeracion
from app.modules.transacciones.router import router
from app.modules.transacciones.schemas import Transaccion
from tests.caja_contexto import (
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    crear_contexto,
)

ID_ORIGINAL = 2001
ID_REVERSO = 2002
MONTO = Decimal("40.00")
FECHA = 20261104
TIPO = "Pago_Credito"


def fila(**cambios: Any) -> dict[str, Any]:
    base = {
        "IdTransaccion": ID_ORIGINAL,
        "NumeroComprobante": "COMP-001",
        "RegistroUnico": "SIS000000002",
        "MTI": "0200",
        "STAN": "000001",
        "RRN": "000000000001",
        "TipoOperacion": "Normal",
        "TipoTransaccion": TIPO,
        "IdCuenta": 501,
        "IdCuentaDestino": None,
        "IdTarjeta": None,
        "IdCanal": 9,
        "IdTerminal": None,
        "IdAgencia": "001",
        "IdJornadaCaja": None,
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
    return {**base, **cambios}


def reverso() -> dict[str, Any]:
    return fila(
        IdTransaccion=ID_REVERSO,
        MTI="0400",
        TipoOperacion="Reverso",
        IdTransaccionRelacionada=ID_ORIGINAL,
        CreadoPor=ID_SUPERVISOR,
    )


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    contexto = crear_contexto(
        monkeypatch, router, repo, roles=("SUPERVISOR",), id_interno=ID_SUPERVISOR
    )
    contexto.conn.in_transaction.return_value = True
    yield contexto


def dependencias() -> Mock:
    deps = Mock()
    deps.verificar_habilitadas.return_value = None
    deps.codigo_pais_origen = "ECU"
    deps.codigo_tipo_movimiento_caja.side_effect = lambda tipo, naturaleza: (
        f"{tipo[:3].upper()}_{naturaleza}"
    )
    deps.numerar.return_value = Numeracion(
        "COMP-REV-001",
        "000005",
        "210000",
        "000005",
        "000000000005",
        None,
        "REV000000005",
    )
    deps.contabilizar.return_value = 778
    return deps


def origen(tipo: str = TIPO) -> Mock:
    return Mock(tipo=tipo)


def preparar(ctx: Contexto, original: dict[str, Any] | None = None) -> None:
    filas = iter((fila() if original is None else original, reverso()))
    ctx.fake("obtener_transaccion", lambda *_: next(filas))
    for metodo, respuesta in {
        "existe_reverso": False,
        "movimientos_de_transaccion": [
            {"IdCuenta": 501, "TipoMovimiento": "D", "RolCuenta": None, "Monto": MONTO}
        ],
        "insertar_transaccion": ID_REVERSO,
        "aplicar_movimiento_cuenta": 10,
        "movimiento_caja_de_transaccion": {
            "IdJornadaCaja": 55,
            "IdAgencia": "001",
            "Monto": MONTO,
            "Codigo": "RET_E",
            "Naturaleza": "E",
        },
        "id_tipo_movimiento_caja": 3,
        "insertar_movimiento_caja": None,
        "marcar_reversada": True,
        "obtener_cuenta": {
            "IdCuenta": 501,
            "IdAgencia": "001",
            "Saldo": Decimal("1000.00"),
            "SaldoRetenido": Decimal("0.00"),
            "Estado": "Activa",
        },
    }.items():
        ctx.fake(metodo, respuesta)
    for metodo, respuesta in (
        ("calcular_totales", TOTALES),
        ("obtener_jornada", {**JORNADA, "Estado": "ABIERTA"}),
        ("obtener_cuadre_de_jornada", None),
        ("exigir_jornada_en_dia_contable", None),
    ):
        ctx.fake(metodo, respuesta, caja_repo)
    ctx.fake("fijar_fecha_contable", FECHA, service)


def reversar(
    ctx: Contexto, deps: Mock | None = None, aprobado: Mock | None = None
) -> Transaccion:
    return service.reversar(
        ctx.conn,
        ctx.usuario,
        ID_SUPERVISOR,
        ID_ORIGINAL,
        "Pago aplicado al crédito equivocado",
        "127.0.0.1",
        deps or dependencias(),
        origen_aprobado=origen() if aprobado is None else aprobado,
    )


def codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


def test_reversa_en_la_transaccion_del_origen(ctx: Contexto) -> None:
    preparar(ctx)
    deps, aprobado = dependencias(), origen()

    resultado = reversar(ctx, deps, aprobado)

    assert resultado.id_transaccion == ID_REVERSO
    ctx.conn.begin.assert_not_called()  # la transacción es del módulo de crédito
    datos = ctx.llamadas["insertar_transaccion"][0][0]
    assert (datos["mti"], datos["id_relacionada"], datos["creado_por"]) == (
        "0400",
        ID_ORIGINAL,
        ID_SUPERVISOR,
    )
    assert ctx.llamadas["aplicar_movimiento_cuenta"] == [
        (ID_REVERSO, 501, "C", None, MONTO, FECHA)
    ]
    deps.revertir_comisiones.assert_called_once_with(ctx.conn, ID_ORIGINAL, ID_REVERSO)
    asiento = deps.contabilizar.call_args.args[1]
    assert isinstance(asiento, DatosAsiento)
    assert asiento.id_transaccion_original == ID_ORIGINAL
    assert ctx.llamadas["marcar_reversada"] == [(ID_ORIGINAL,)]
    original = aprobado.preparar.call_args.args[1]
    assert original["IdTransaccion"] == ID_ORIGINAL
    aprobado.completar.assert_called_once_with(
        ctx.conn, original, ID_REVERSO, ID_SUPERVISOR
    )
    assert not ctx.llamadas["insertar_movimiento_caja"]
    assert "motivo=Pago aplicado" in ctx.eventos[-1].descripcion


def test_comparte_instante_con_el_calendario(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    preparar(ctx)
    instante = datetime(2026, 11, 6, 19)
    reloj = Mock(side_effect=[instante, AssertionError("Se volvió a leer el reloj")])
    monkeypatch.setattr(service, "ahora_ecuador", reloj)
    reversar(ctx)
    assert ctx.llamadas["fijar_fecha_contable"] == [(instante,)]
    assert ctx.llamadas["insertar_transaccion"][0][0]["fecha_hora"] == instante


def test_exige_la_transaccion_del_origen(ctx: Contexto) -> None:
    preparar(ctx)
    ctx.conn.in_transaction.return_value = False
    with pytest.raises(RuntimeError, match="transacción activa"):
        reversar(ctx)
    assert not ctx.llamadas.get("insertar_transaccion")


def test_sin_origen_abre_su_propia_transaccion(ctx: Contexto) -> None:
    preparar(ctx, fila(TipoTransaccion="Retiro"))
    service.reversar(
        ctx.conn,
        ctx.usuario,
        ID_SUPERVISOR,
        ID_ORIGINAL,
        "Motivo",
        "ip",
        dependencias(),
    )
    ctx.conn.begin.assert_called_once()


def test_concurrencia_ya_marcada_por_el_origen_es_idempotente(ctx: Contexto) -> None:
    preparar(ctx)
    ctx.fake("marcar_reversada", False)
    filas = iter((fila(), fila(Estado="Reversada"), reverso()))
    ctx.fake("obtener_transaccion", lambda *_: next(filas))
    assert reversar(ctx).id_transaccion == ID_REVERSO


@pytest.mark.parametrize(
    ("original", "simulacion", "esperado"),
    [
        ({"Estado": "Reversada"}, None, "TRANSACCION_YA_REVERSADA"),
        ({}, ("existe_reverso", True), "TRANSACCION_YA_REVERSADA"),
        ({"TipoOperacion": "Reverso"}, None, "TRANSACCION_NO_REVERSABLE"),
        ({"Estado": "Rechazada"}, None, "TRANSACCION_NO_REVERSABLE"),
        ({}, ("movimientos_de_transaccion", []), "TRANSACCION_NO_REVERSABLE"),
        ({"TipoTransaccion": "Retiro"}, None, "REVERSO_NO_SOPORTADO"),
        ({"IdTerminal": 4}, None, "REVERSO_NO_SOPORTADO"),
        ({"CreadoPor": ID_SUPERVISOR}, None, "AUTORREVERSO_NO_PERMITIDO"),
        (
            {"IdJornadaCaja": 55},
            ("obtener_jornada", {"Estado": "CERRADA"}, caja_repo),
            "JORNADA_CERRADA",
        ),
        (
            {"IdJornadaCaja": 55},
            ("obtener_cuadre_de_jornada", {"IdCuadreCaja": 1}, caja_repo),
            "JORNADA_EN_CUADRE",
        ),
        (
            {"IdJornadaCaja": 55},
            ("movimiento_caja_de_transaccion", None),
            "TRANSACCION_INCONSISTENTE",
        ),
        ({}, ("marcar_reversada", False), "TRANSACCION_YA_REVERSADA"),
    ],
)
def test_conflictos_409(
    ctx: Contexto,
    original: dict[str, Any],
    simulacion: tuple[Any, ...] | None,
    esperado: str,
) -> None:
    preparar(ctx, fila(**original))
    if simulacion is not None:
        ctx.fake(*simulacion)
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert (error.value.status_code, codigo(error)) == (409, esperado)
    assert ctx.eventos[-1].resultado == "Fallido"


def test_no_encontrada_y_fuera_de_alcance_responden_404(ctx: Contexto) -> None:
    preparar(ctx)
    ctx.fake("obtener_transaccion", None)
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert error.value.status_code == 404
    preparar(ctx, fila(AgenciaOperacion="002"))
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert error.value.status_code == 404


@pytest.mark.parametrize(
    ("cuenta", "esperado"),
    [
        ({"Estado": "Bloqueada"}, (409, "CUENTA_NO_ACTIVA")),
        ({"Saldo": Decimal(10)}, (422, "FONDOS_INSUFICIENTES")),
        ({"SaldoRetenido": Decimal("990.00")}, (422, "FONDOS_INSUFICIENTES")),
    ],
)
def test_la_cuenta_debe_admitir_el_debito(
    ctx: Contexto, cuenta: dict[str, Any], esperado: tuple[int, str]
) -> None:
    preparar(ctx)
    ctx.fake(
        "movimientos_de_transaccion",
        [{"IdCuenta": 501, "TipoMovimiento": "C", "RolCuenta": None, "Monto": MONTO}],
    )
    ctx.fake(
        "obtener_cuenta",
        {
            "IdCuenta": 501,
            "Saldo": Decimal("1000.00"),
            "SaldoRetenido": Decimal(0),
            "Estado": "Activa",
            **cuenta,
        },
    )
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert (error.value.status_code, codigo(error)) == esperado


def test_abonos_previos_cuentan_como_disponible(ctx: Contexto) -> None:
    """E7-08 devuelve primero la comisión: ese abono cubre el débito del principal."""
    ctx.fake(
        "obtener_cuenta",
        {"Saldo": Decimal(30), "SaldoRetenido": Decimal(0), "Estado": "Activa"},
    )
    movimientos = [
        {"IdCuenta": 501, "TipoMovimiento": "C", "RolCuenta": None, "Monto": MONTO}
    ]
    with pytest.raises(HTTPException):
        service.verificar_cuentas_del_reverso(ctx.conn, movimientos)
    service.verificar_cuentas_del_reverso(
        ctx.conn, movimientos, abonos_previos={501: Decimal(10)}
    )


@pytest.mark.parametrize(
    ("ajuste", "esperado"),
    [
        ("sin_asiento", "ASIENTO_NO_GENERADO"),
        ("sin_registro_unico", "CONFIGURACION_INCOMPLETA"),
    ],
)
def test_configuracion_incompleta_responde_500(
    ctx: Contexto, ajuste: str, esperado: str
) -> None:
    preparar(ctx)
    deps = dependencias()
    if ajuste == "sin_asiento":
        deps.contabilizar.return_value = None
    else:
        deps.numerar.return_value = Numeracion(
            "COMP", "000005", "210000", "000005", "000000000005", None, None
        )
    with pytest.raises(HTTPException) as error:
        reversar(ctx, deps)
    assert (error.value.status_code, codigo(error)) == (500, esperado)
    assert not ctx.llamadas["marcar_reversada"]


def test_dependencias_no_habilitadas_no_tocan_la_base(ctx: Contexto) -> None:
    preparar(ctx)
    deps = dependencias()
    deps.verificar_habilitadas.side_effect = HTTPException(501, {"code": "NO"})
    with pytest.raises(HTTPException):
        reversar(ctx, deps)
    assert not ctx.llamadas["obtener_transaccion"]


@pytest.mark.parametrize(
    ("naturaleza", "tipo_caja", "esperado"), [("E", "RET_I", "I"), ("I", "PAG_E", "E")]
)
def test_con_jornada_mueve_la_caja_al_reves(
    ctx: Contexto, naturaleza: str, tipo_caja: str, esperado: str
) -> None:
    tipo = "Retiro" if naturaleza == "E" else TIPO
    preparar(ctx, fila(IdJornadaCaja=55, TipoTransaccion=tipo))
    ctx.fake(
        "movimiento_caja_de_transaccion",
        {"IdAgencia": "001", "Monto": MONTO, "Naturaleza": naturaleza},
    )
    reversar(ctx, aprobado=origen(tipo))
    assert ctx.llamadas["id_tipo_movimiento_caja"] == [(tipo_caja, esperado)]
    assert ctx.llamadas["insertar_movimiento_caja"][0][:2] == (ID_REVERSO, 55)


def test_sin_tipo_de_movimiento_de_caja_no_reversa(ctx: Contexto) -> None:
    preparar(ctx, fila(IdJornadaCaja=55))
    ctx.fake("id_tipo_movimiento_caja", None)
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert codigo(error) == "CONFIGURACION_INCOMPLETA"


def test_reversar_un_ingreso_exige_efectivo_en_caja(ctx: Contexto) -> None:
    preparar(ctx, fila(IdJornadaCaja=55))
    ctx.fake(
        "movimiento_caja_de_transaccion",
        {"IdAgencia": "001", "Monto": Decimal("999999.00"), "Naturaleza": "I"},
    )
    with pytest.raises(HTTPException) as error:
        reversar(ctx)
    assert codigo(error) == "EFECTIVO_INSUFICIENTE_EN_CAJA"
