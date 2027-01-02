"""Inventario por denominaciones y validaciones del reverso, sin base de datos."""

import json
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.caja import inventario
from app.modules.caja.schemas import Desglose
from app.modules.transacciones import repository as repo
from app.modules.transacciones import reversos

JORNADA = 55


def piezas(**cantidades: int) -> list[Desglose]:
    return [
        Desglose.model_validate({"idDenominacion": int(id_[1:]), "cantidad": n})
        for id_, n in cantidades.items()
    ]


def conexion(*escalares: Any, filas: list[tuple[int, int]] | None = None) -> MagicMock:
    conn = MagicMock()
    conn.scalar.side_effect = list(escalares)
    conn.execute.return_value.tuples.return_value = filas or []
    return conn


def codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


def test_iniciar_exige_dotacion_con_desglose():
    with pytest.raises(HTTPException) as error:
        inventario.iniciar(conexion(None), JORNADA, 3)
    assert codigo(error) == "DOTACION_SIN_DESGLOSE"
    conn = conexion(1)
    inventario.iniciar(conn, JORNADA, 3)
    conn.execute.assert_called_once()


@pytest.mark.parametrize(
    ("incompleto", "filas"), [(1, []), (None, [(1, -2)])], ids=["hueco", "negativo"]
)
def test_existencias_no_conciliadas(incompleto, filas):
    with pytest.raises(HTTPException) as error:
        inventario.existencias(conexion(incompleto, filas=filas), JORNADA)
    assert codigo(error) == "INVENTARIO_NO_CONCILIADO"


@pytest.mark.parametrize(
    ("desglose", "esperado"),
    [
        (None, "DESGLOSE_REQUERIDO"),
        (piezas(d1=6), "PIEZAS_INSUFICIENTES"),
        (piezas(d2=1), "PIEZAS_INSUFICIENTES"),
        (piezas(d1=5), None),
    ],
)
def test_egreso_exige_piezas_disponibles(desglose, esperado):
    conn = conexion(None, filas=[(1, 5)])
    if esperado is None:
        inventario.validar_egreso(conn, JORNADA, desglose)
        return
    with pytest.raises(HTTPException) as error:
        inventario.validar_egreso(conn, JORNADA, desglose)
    assert codigo(error) == esperado


def test_conteo_confirmado_se_guarda_por_denominacion():
    with pytest.raises(HTTPException) as error:
        inventario.confirmar_conteo(conexion(None), JORNADA, None, Decimal(10))
    assert codigo(error) == "DESGLOSE_REQUERIDO"
    conn = conexion(None)
    inventario.confirmar_conteo(conn, JORNADA, piezas(d2=1, d1=3), Decimal(10))
    assert json.loads(conn.execute.call_args.args[1]["piezas"]) == {"1": 3, "2": 1}


@pytest.mark.parametrize(
    ("guardado", "coincide"), [(None, False), ('{"1": 4}', False), ('{"1": 5}', True)]
)
def test_devolucion_y_cierre_coinciden_con_el_conteo(guardado, coincide):
    def devolver():
        inventario.validar_devolucion_final(conexion(guardado), JORNADA, piezas(d1=5))

    def cerrar():
        inventario.validar_cierre(conexion(guardado, filas=[(1, 5)]), JORNADA)

    for accion, esperado in (
        (devolver, "DEVOLUCION_NO_COINCIDE_CON_CONTEO"),
        (cerrar, "INVENTARIO_NO_CONCILIADO"),
    ):
        if coincide:
            accion()
            continue
        with pytest.raises(HTTPException) as error:
            accion()
        assert codigo(error) == esperado


def _propuesta(desglose: list[Desglose] | None) -> reversos.PropuestaReverso:
    return reversos.PropuestaReverso(
        motivo="x", desglose=desglose, id_solicitante=7, organizacion="o", ip="::1"
    )


@pytest.mark.parametrize(
    ("trazada", "desglose", "esperado"),
    [
        (False, piezas(d1=4), "JORNADA_SIN_INVENTARIO"),
        (True, None, "DESGLOSE_REVERSO_INVALIDO"),
        (True, piezas(d1=3), "DESGLOSE_REVERSO_INVALIDO"),
        (True, piezas(d1=4), None),
    ],
)
def test_reverso_de_deposito_valida_las_piezas(
    monkeypatch, trazada, desglose, esperado
):
    egreso = Mock()
    monkeypatch.setattr(inventario, "existe", lambda *_: trazada)
    monkeypatch.setattr(inventario, "validar_egreso", egreso)
    monkeypatch.setattr(
        reversos,
        "monto_de_desglose",
        lambda _, d: sum((Decimal(10) * p.cantidad for p in d), Decimal(0)),
    )
    movimiento = cast(repo.Fila, {"Monto": Decimal(40), "Naturaleza": "I"})
    if esperado is None:
        reversos._validar_efectivo_fisico(
            MagicMock(), JORNADA, movimiento, _propuesta(desglose)
        )
        egreso.assert_called_once()
        return
    with pytest.raises(HTTPException) as error:
        reversos._validar_efectivo_fisico(
            MagicMock(), JORNADA, movimiento, _propuesta(desglose)
        )
    assert codigo(error) == esperado
    egreso.assert_not_called()


@pytest.mark.parametrize("cambio", [None, "IdTransaccionRelacionada", "Monto"])
def test_comision_sin_trazabilidad_impide_el_reverso(monkeypatch, cambio):
    original = cast(
        repo.Fila,
        {
            "IdTransaccion": 1,
            "IdCuenta": 501,
            "IdCuentaDestino": None,
            "AgenciaOperacion": "001",
        },
    )
    cobro = {
        "IdTransaccion": 2,
        "TipoTransaccion": "Cobro_Comision",
        "TipoOperacion": "Normal",
        "Estado": "Completada",
        "IdTransaccionRelacionada": 1,
        "IdCuenta": 501,
        "AgenciaOperacion": "001",
        "IdJornadaCaja": None,
        "Monto": Decimal(2),
    }
    if cambio:
        cobro[cambio] = 99
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.return_value = [
        {"IdTransaccionCobro": 2, "MontoAplicado": Decimal(2)}
    ]
    monkeypatch.setattr(repo, "obtener_transaccion", Mock(return_value=cobro))
    monkeypatch.setattr(repo, "existe_reverso", Mock(return_value=False))
    monkeypatch.setattr(
        repo,
        "movimientos_de_transaccion",
        Mock(
            return_value=[{"IdCuenta": 501, "TipoMovimiento": "D", "Monto": Decimal(2)}]
        ),
    )
    if cambio is None:
        assert reversos.cobros_de(conn, original) == [cobro]
        return
    with pytest.raises(HTTPException) as error:
        reversos.cobros_de(conn, original)
    assert codigo(error) == "COMISION_SIN_TRAZABILIDAD"
