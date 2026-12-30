"""E4-06 (#384), PR 1: día contable cerrado y fecha modificable (Python).

Sin BD: conexión simulada o repositorio monkeypatcheado. Un día con fila en
Contabilidad.CierreDiario (EN_CIERRE o CERRADO) rechaza asientos con 409 DIA_CERRADO
dentro del applock; el THROW 56110 del trigger se traduce al mismo 409.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import traducir_error_bd
from app.modules.contabilidad import asientos, repository, service
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento


def _sql(conn) -> str:
    return " ".join(str(conn.execute.call_args.args[0]).split())


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


# ---------------------------------------------------------------------------
# repository.dia_cerrado
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("cerrado", "esperado"), [(1, True), (0, False)])
def test_dia_cerrado_lee_cierre_diario_con_holdlock(cerrado, esperado):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {
        "cerrado": cerrado
    }

    assert repository.dia_cerrado(conn, 330) is esperado
    sql = _sql(conn)
    assert "FROM Contabilidad.CierreDiario WITH (HOLDLOCK)" in sql
    assert "WHERE IdFechaContable = :id" in sql
    assert conn.execute.call_args.args[1] == {"id": 330}


def test_dia_cerrado_cuenta_en_cierre_y_cerrado():
    # Cualquier fila es un día no disponible: EN_CIERRE o CERRADO (sin filtrar Estado)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {"cerrado": 1}

    repository.dia_cerrado(conn, 330)

    assert "Estado" not in _sql(conn)


def test_dia_cerrado_tolera_la_base_sin_migrar():
    # Antes de aplicar 202611302100 no hay días cerrados (no falla la contabilidad)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {"cerrado": 0}

    repository.dia_cerrado(conn, 330)

    assert (
        "IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL "
        "SELECT CAST(0 AS bit) AS cerrado;" in _sql(conn)
    )


# ---------------------------------------------------------------------------
# repository.fecha_modificable
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fila", "modificable", "motivo"),
    [
        ({"modificable": True, "motivo": None}, True, None),
        (
            {"modificable": False, "motivo": "FECHA_NO_ENCONTRADA"},
            False,
            "FECHA_NO_ENCONTRADA",
        ),
        ({"modificable": False, "motivo": "FECHA_EN_CURSO"}, False, "FECHA_EN_CURSO"),
        ({"modificable": False, "motivo": "DIA_CERRADO"}, False, "DIA_CERRADO"),
        ({"modificable": False, "motivo": "PERIODO_CERRADO"}, False, "PERIODO_CERRADO"),
        (
            {"modificable": False, "motivo": "FECHA_CON_MOVIMIENTOS"},
            False,
            "FECHA_CON_MOVIMIENTOS",
        ),
    ],
)
def test_fecha_modificable_llama_a_la_funcion_de_la_base(fila, modificable, motivo):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = fila

    resultado = repository.fecha_modificable(conn, date(2026, 12, 25))

    assert resultado == repository.FechaModificable(modificable, motivo)
    assert "FROM Contabilidad.fn_FechaModificable(:fecha)" in _sql(conn)
    assert conn.execute.call_args.args[1] == {"fecha": date(2026, 12, 25)}


def test_fecha_modificable_sin_fila_es_un_error_interno():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    with pytest.raises(RuntimeError):
        repository.fecha_modificable(conn, date(2026, 12, 25))


# ---------------------------------------------------------------------------
# 409 DIA_CERRADO en los puntos que insertan asientos (dentro del applock)
# ---------------------------------------------------------------------------


@pytest.fixture
def motor(monkeypatch):
    """Repositorio falso para generar_asiento y reversar: día y mes abiertos."""
    llamadas: list[str] = []
    estado: dict[str, Any] = {"cerrado": False}

    def dia_cerrado(conn, id_fecha):
        llamadas.append(f"dia_cerrado:{id_fecha}")
        return estado["cerrado"]

    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: llamadas.append("applock")
    )
    monkeypatch.setattr(repository, "buscar_asiento_evento", Mock(return_value=None))
    monkeypatch.setattr(repository, "estado_apertura", lambda c, p: (True, False))
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        Mock(return_value={"fecha": date(2026, 11, 10), "es_dia_contable": True}),
    )
    monkeypatch.setattr(repository, "periodo_abierto", Mock(return_value=True))
    monkeypatch.setattr(repository, "dia_cerrado", dia_cerrado)
    monkeypatch.setattr(
        repository,
        "obtener_plantilla",
        Mock(
            return_value={
                "IdPlantillaAsiento": 1,
                "IdConceptoContable": 1,
                "Origen": "CAJA",
                "IdTipoAsiento": 3,
                "Nombre": "Depósito",
                "Estado": True,
            }
        ),
    )
    monkeypatch.setattr(
        repository,
        "obtener_lineas_plantilla",
        Mock(
            return_value=[
                {
                    "IdCuentaContable": cuenta,
                    "TipoMovimiento": lado,
                    "ComponenteImporte": "MONTO",
                    "Estado": True,
                    "EsImputable": True,
                    "CodigoCuenta": "11010510",
                }
                for cuenta, lado in ((4, "DEBITO"), (16, "CREDITO"))
            ]
        ),
    )
    insertar = Mock(return_value=10)
    monkeypatch.setattr(repository, "insertar_asiento_automatico", insertar)
    monkeypatch.setattr(repository, "insertar_lineas_asiento", Mock())
    monkeypatch.setattr(repository, "contabilizar_asiento", Mock())
    encolar = Mock()
    monkeypatch.setattr(asientos, "encolar_evento", encolar)
    estado.update(llamadas=llamadas, insertar=insertar, encolar=encolar)
    return estado


_OPERACION = OperacionContable(
    codigo_plantilla="DEP_EFECTIVO_CAJA",
    clave_evento="TRANSACCION:1",
    id_agencia="001",
    id_fecha_contable=2,
    id_usuario=3,
    fecha_hora=datetime(2026, 11, 10, 12),
    importes={"MONTO": Decimal("100.00")},
    id_transaccion=1,
)


def test_motor_rechaza_un_dia_cerrado_con_409(motor):
    motor["cerrado"] = True

    with (
        create_engine("sqlite://").begin() as conn,
        pytest.raises(HTTPException) as error,
    ):
        generar_asiento(conn, _OPERACION)

    assert error.value.status_code == 409
    assert _codigo(error) == "DIA_CERRADO"
    motor["insertar"].assert_not_called()
    motor["encolar"].assert_not_called()
    # Dentro del applock, con el día del asiento
    assert motor["llamadas"].index("applock") < motor["llamadas"].index("dia_cerrado:2")


def test_motor_contabiliza_si_el_dia_esta_abierto(motor):
    with create_engine("sqlite://").begin() as conn:
        assert generar_asiento(conn, _OPERACION) == 10

    assert "dia_cerrado:2" in motor["llamadas"]
    motor["encolar"].assert_called_once()


def test_reverso_rechaza_si_el_dia_vigente_esta_cerrado(motor, monkeypatch):
    # El espejo va en el día contable vigente: si ese día está cerrado, 409
    motor["cerrado"] = True
    monkeypatch.setattr(service, "ahora_ecuador", lambda: datetime(2026, 11, 10, 12))
    monkeypatch.setattr(repository, "fijar_dia_contable", lambda c, f: 7)
    monkeypatch.setattr(repository, "movimientos_asiento", Mock(return_value=[]))
    conn = MagicMock()
    conn.in_transaction.return_value = True
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "IdTipoAsiento": 3,
        "IdAgencia": "001",
        "IdConceptoContable": 1,
        "Origen": "CAJA",
        "Estado": "CONTABILIZADO",
        "IdAsientoReversion": None,
        "IdTransaccion": None,
    }

    with pytest.raises(HTTPException) as error:
        asientos.reversar(conn, 10, "Error de digitación", actor=3)

    assert _codigo(error) == "DIA_CERRADO"
    assert "dia_cerrado:7" in motor["llamadas"]
    motor["insertar"].assert_not_called()


@pytest.mark.parametrize(("cerrado", "codigo"), [(True, "DIA_CERRADO"), (False, None)])
def test_boveda_comprueba_el_dia_dentro_del_applock(monkeypatch, cerrado, codigo):
    llamadas: list[str] = []
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: llamadas.append("applock")
    )
    monkeypatch.setattr(
        repository,
        "periodo_boveda",
        lambda c, i: {"fecha": date(2026, 11, 10), "estado": "ABIERTO"},
    )
    monkeypatch.setattr(
        repository,
        "dia_cerrado",
        lambda c, i: llamadas.append(f"dia_cerrado:{i}") or cerrado,
    )

    class Seguir(Exception):
        """Corta el flujo después de la comprobación del día."""

    def cortar(*args, **kwargs):
        raise Seguir

    monkeypatch.setattr(repository, "obtener_plantilla", cortar)
    monkeypatch.setattr(repository, "plantilla_boveda", cortar)
    conn = MagicMock()
    conn.in_transaction.return_value = True

    esperado = HTTPException if cerrado else Seguir
    with pytest.raises(esperado) as error:
        service.contabilizar_boveda(
            conn,
            agencia="001",
            tipo="Ingreso",
            naturaleza="I",
            monto=Decimal("10.00"),
            fecha_contable=330,
            actor=3,
            movimiento=1,
            ahora=datetime(2026, 11, 10, 12),
        )

    assert llamadas[:2] == ["applock", "dia_cerrado:330"]
    if codigo:
        assert _codigo(error) == codigo


# ---------------------------------------------------------------------------
# THROW 56110 del trigger -> 409 DIA_CERRADO
# ---------------------------------------------------------------------------


def test_throw_del_trigger_se_traduce_a_dia_cerrado():
    exc = IntegrityError(
        "INSERT ...",
        {},
        Exception("[42000] El dia contable esta cerrado (56110) (SQLExecDirectW)"),
    )

    error = traducir_error_bd(exc)
    detalle = cast(dict[str, str], error.detail)

    assert error.status_code == 409
    assert detalle["code"] == "DIA_CERRADO"
    # Mensaje fijo: sin datos de la petición
    assert detalle["message"] == "El día contable está cerrado o en cierre."


def test_el_409_del_codigo_y_el_de_la_base_son_iguales():
    del_codigo = asientos.error_dia_cerrado()
    assert isinstance(del_codigo, HTTPException)
    del_trigger = traducir_error_bd(
        IntegrityError("x", {}, Exception("(56110) (SQLExecDirectW)"))
    )

    assert del_codigo.status_code == del_trigger.status_code == 409
    assert del_codigo.detail == del_trigger.detail
