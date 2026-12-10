"""CAJ · Compatibilidad del mínimo de apertura (E0-09) con el máximo por caja (sin BD)."""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.parametros import minimo_apertura as m
from tests.caja_contexto import detalle

HOY = date(2026, 12, 10)
CAJA_001 = m.Maximo(1, "C01", "001", Decimal(8000))
CAJA_002 = m.Maximo(2, "C02", "002", Decimal(4000))


def tramo(agencia: str | None, valor: str, desde: date, hasta: date | None = None):
    return m.Tramo(agencia, Decimal(valor), desde, hasta)


def test_el_valor_de_la_agencia_prevalece_sobre_el_institucional() -> None:
    tramos = [tramo(None, "5000", HOY), tramo("002", "3000", HOY)]
    assert m.minimo(tramos, "002", HOY) == Decimal(3000)
    assert m.minimo(tramos, "001", HOY) == Decimal(5000)
    assert m.minimo([], "001", HOY) is None


def test_sin_minimo_no_hay_conflictos() -> None:
    assert m.conflictos([], [CAJA_001, CAJA_002], HOY) == []


def test_minimo_institucional_por_encima_de_un_maximo() -> None:
    tramos = [tramo(None, "5000", HOY)]
    [conflicto] = m.conflictos(tramos, [CAJA_001, CAJA_002], HOY)
    assert (conflicto.caja, conflicto.minimo, conflicto.desde) == (
        CAJA_002,
        Decimal(5000),
        HOY,
    )


def test_el_valor_propio_de_la_agencia_evita_el_conflicto() -> None:
    tramos = [tramo(None, "5000", HOY), tramo("002", "3000", HOY)]
    assert m.conflictos(tramos, [CAJA_001, CAJA_002], HOY) == []


def test_limite_exacto_es_compatible() -> None:
    assert m.conflictos([tramo(None, "4000", HOY)], [CAJA_002], HOY) == []


def test_considera_valores_futuros_y_el_fin_de_un_valor_propio() -> None:
    futuro = date(2027, 1, 1)
    # El valor propio de 002 termina el 31/12; desde el 01/01 rige el institucional.
    tramos = [
        tramo(None, "5000", HOY),
        tramo("002", "3000", HOY, date(2026, 12, 31)),
    ]
    [conflicto] = m.conflictos(tramos, [CAJA_002], HOY)
    assert conflicto.desde == futuro
    # Un aumento programado del institucional también cuenta.
    tramos = [tramo(None, "3000", HOY, date(2026, 12, 31)), tramo(None, "9000", futuro)]
    assert [c.caja for c in m.conflictos(tramos, [CAJA_001, CAJA_002], HOY)] == [
        CAJA_001,
        CAJA_002,
    ]


def test_ignora_tramos_vencidos() -> None:
    tramos = [tramo(None, "9000", date(2026, 1, 1), date(2026, 12, 9))]
    assert m.conflictos(tramos, [CAJA_002], HOY) == []


def test_programado_cierra_el_tramo_del_mismo_alcance() -> None:
    actuales = [tramo(None, "3000", HOY), tramo("002", "2000", HOY)]
    nuevos = m.programado(actuales, None, Decimal(6000), date(2026, 12, 20))
    assert nuevos == [
        tramo(None, "3000", HOY, date(2026, 12, 19)),
        tramo("002", "2000", HOY),
        tramo(None, "6000", date(2026, 12, 20)),
    ]


def _conn(tramos: list[tuple], cajas: list[tuple]) -> MagicMock:
    conn = MagicMock()
    conn.execute.side_effect = [iter(tramos), iter(cajas)]
    return conn


def test_validar_programacion_rechaza_y_lista_las_cajas() -> None:
    conn = _conn([], [(2, "C02", "002", Decimal(4000))])
    with pytest.raises(HTTPException) as error:
        m.validar_programacion(conn, None, Decimal(5000), HOY, None, HOY)
    cuerpo = detalle(error.value)
    assert error.value.status_code == 422
    assert cuerpo["code"] == "MINIMO_SUPERA_LIMITE_CAJA"
    assert cuerpo["bloqueos"] == [
        "002/C02: máximo 4000.00, mínimo 5000.00 desde 2026-12-10"
    ]


def test_validar_programacion_acepta_un_valor_compatible() -> None:
    conn = _conn([(None, "9000", HOY, None)], [(2, "C02", "002", Decimal(4000))])
    # Un valor propio de 002 por debajo del máximo deja de lado el institucional.
    m.validar_programacion(conn, "002", Decimal(3500), HOY, None, HOY)


def test_validar_programacion_rechaza_cero() -> None:
    with pytest.raises(HTTPException) as error:
        m.validar_programacion(MagicMock(), None, Decimal(0), HOY, None, HOY)
    assert detalle(error.value)["code"] == "VALOR_FUERA_DE_RANGO"


def test_validar_estado_tras_cancelar_y_valores_ilegibles() -> None:
    conn = _conn(
        [(None, "5000", HOY, None), ("002", "no-es-numero", HOY, None)],
        [(2, "C02", "002 ", Decimal(4000))],
    )
    with pytest.raises(HTTPException) as error:
        m.validar_estado(conn, HOY)
    assert detalle(error.value)["code"] == "MINIMO_SUPERA_LIMITE_CAJA"


def test_validar_maximo_usa_su_propio_codigo() -> None:
    conn = MagicMock()
    conn.execute.return_value = iter([(None, "5000", HOY, None)])
    with pytest.raises(HTTPException) as error:
        m.validar_maximo(conn, CAJA_002, HOY)
    assert detalle(error.value)["code"] == "LIMITE_INFERIOR_AL_MINIMO"
    conn.execute.return_value = iter([(None, "5000", HOY, None)])
    m.validar_maximo(conn, CAJA_001, HOY)


# --- Enganches en E0-09 -----------------------------------------------------------------

DEFINICION = {
    "IdParametro": 90,
    "Clave": m.CLAVE,
    "Modulo": "Caja",
    "TipoDato": "Decimal",
    "ValorMinimo": Decimal("0.01"),
    "ValorMaximo": None,
    "ValoresPermitidos": None,
    "Estado": "A",
    "AdmiteAgencia": True,
}


def test_programar_el_minimo_valida_contra_los_maximos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.parametros import general

    llamadas: list[tuple] = []
    monkeypatch.setattr(general, "definicion", lambda *_a, **_k: dict(DEFINICION))
    monkeypatch.setattr(
        m, "validar_programacion", lambda *args: llamadas.append(args[1:])
    )
    monkeypatch.setattr("app.modules.parametros.service.hoy", lambda: HOY)
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = 1
    general.validar(conn, m.CLAVE, "5000", HOY, None, "002")
    assert llamadas == [("002", Decimal(5000), HOY, None, HOY)]
    # Otras claves no pasan por la validación del mínimo.
    otra = {**DEFINICION, "Clave": "CAJ_MONTO_ORIGEN_FONDOS"}
    monkeypatch.setattr(general, "definicion", lambda *_a, **_k: otra)
    general.validar(conn, "CAJ_MONTO_ORIGEN_FONDOS", "5000", HOY, None, None)
    assert len(llamadas) == 1


@pytest.mark.parametrize(("clave", "veces"), [(m.CLAVE, 1), ("OTRA_CLAVE", 0)])
def test_cancelar_un_valor_futuro_revalida_el_estado(
    monkeypatch: pytest.MonkeyPatch, clave: str, veces: int
) -> None:
    from datetime import timedelta

    from app.modules.parametros import general, mantenimiento

    futuro = HOY + timedelta(days=5)
    valor = {
        "IdParametroValor": 7,
        "IdAgencia": "002",
        "VigenciaDesde": futuro,
        "Estado": "A",
        "IdValorAnterior": None,
        "VigenciaHastaAnterior": None,
    }
    monkeypatch.setattr(general, "definicion", lambda *_a, **_k: {})
    monkeypatch.setattr(general, "historial", lambda *_a: [valor])
    revisiones: list[date] = []
    monkeypatch.setattr(m, "validar_estado", lambda _c, fecha: revisiones.append(fecha))
    mantenimiento.cancelar_futuro(MagicMock(), clave, 7, "002", HOY)
    assert revisiones == [HOY] * veces
