"""PAR-I01: cierre con reasignación, apertura autorizada y segmento con vigencia."""

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects import mssql

from app.modules.organizacion import aprobacion, segmento, service
from app.modules.organizacion import repository as repo
from app.modules.organizacion.schemas import MatrizOficina, PropuestaCierreAgencia

sqlite3.register_adapter(Decimal, str)
VENTANILLA = {"TipoAgencia": "Ventanilla", "Estado": "A"}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


@pytest.fixture
def limpia(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Oficina sin cuentas, créditos, recursos ni cajeros."""
    monkeypatch.setattr(repo, "bloquear_corte_asignaciones", lambda _: None)
    monkeypatch.setattr(repo, "cuentas_asignadas", lambda *_: (0, []))
    monkeypatch.setattr(repo, "dependencias_activas", lambda *_: [])
    monkeypatch.setattr(repo, "tiene_creditos_vigentes", lambda *_: False)
    monkeypatch.setattr(service, "_cajeros_vigentes", lambda _: False)
    monkeypatch.setattr(repo, "operaciones_en_curso", lambda *_: [])
    monkeypatch.setattr(service.traspaso, "diferencias", lambda *_: [])
    return monkeypatch


def test_cierre_pide_reasignar_las_cuentas(limpia: pytest.MonkeyPatch) -> None:
    limpia.setattr(repo, "cuentas_asignadas", lambda *_: (3, []))
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_CUENTAS"


def test_cierre_con_creditos_vigentes_o_matriz_se_rechaza(
    limpia: pytest.MonkeyPatch,
) -> None:
    service.validar_cierre(MagicMock(), "005", VENTANILLA)
    limpia.setattr(repo, "tiene_creditos_vigentes", lambda *_: True)
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_OPERACION"
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(
            MagicMock(), "001", {"TipoAgencia": "Matriz", "Estado": "A"}
        )
    assert _codigo(error) == "MATRIZ_NO_DESACTIVABLE"


@pytest.mark.parametrize(
    ("aviso", "dispuesto", "valido"),
    [
        ("2026-12-05", False, True),
        ("2026-12-06", False, False),
        (None, False, False),
        (None, True, True),
    ],
)
def test_aviso_de_cierre_con_cinco_dias(
    aviso: str | None, dispuesto: bool, valido: bool
) -> None:
    datos = {
        "estado": "C",
        "fechaCierre": "2026-12-10",
        "resolucionCierre": "CA-2026-10",
        "motivo": "Cierre",
        "fechaAvisoCierre": aviso,
        "cierreDispuestoPorControl": dispuesto,
    }
    if valido:
        PropuestaCierreAgencia.model_validate(datos)
    else:
        with pytest.raises(ValidationError):
            PropuestaCierreAgencia.model_validate(datos)


@pytest.mark.parametrize(
    ("fila", "bloqueos"),
    [
        ({"TipoAgencia": "Matriz"}, 0),
        ({"TipoAgencia": "Ventanilla"}, 2),
        (
            {
                "TipoAgencia": "Ventanilla",
                "ResolucionApertura": "CA-1",
                "PermisoFuncionamiento": "SEPS-1",
            },
            0,
        ),
    ],
)
def test_apertura_exige_resolucion_y_permiso(
    monkeypatch: pytest.MonkeyPatch, fila: dict[str, str], bloqueos: int
) -> None:
    monkeypatch.setattr(repo, "obtener_agencia", lambda *_, **__: fila)
    assert len(service._bloqueos_autorizacion(MagicMock(), "005")) == bloqueos


@pytest.mark.parametrize(
    ("activos", "esperado"),
    [("80000000.01", 1), ("80000000", 2), ("5000000.01", 3), ("1", 5), ("0", 5)],
)
def test_segmento_por_activos(activos: str, esperado: int) -> None:
    limites = [
        (1, Decimal(80_000_000)),
        (2, Decimal(20_000_000)),
        (3, Decimal(5_000_000)),
        (4, Decimal(1_000_000)),
        (5, Decimal(0)),
    ]
    assert segmento.calcular(Decimal(activos), limites) == esperado


def test_quien_baja_de_segmento_sigue_un_anio_con_el_anterior() -> None:
    assert segmento.rige_desde(2027, 3, 2) == date(2027, 6, 1)
    assert segmento.rige_desde(2027, 2, 3) == date(2028, 6, 1)
    assert segmento.rige_desde(2027, None, 3) == date(2027, 6, 1)


def test_matriz_vacia_o_repetida_se_rechaza() -> None:
    fila = {"codigoTransaccion": "Deposito", "permitida": True}
    for actividades in ([], [fila, fila]):
        with pytest.raises(ValidationError):
            MatrizOficina.model_validate({"actividades": actividades, "motivo": "Alta"})


def test_cierre_con_saldo_sin_regularizar_u_operaciones_en_curso(
    limpia: pytest.MonkeyPatch,
) -> None:
    saldo = {"codigo_cuenta": "210135", "importe": Decimal("-10.00")}
    limpia.setattr(service.traspaso, "diferencias", lambda *_: [saldo])
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_SALDOS"
    assert "210135" in str(error.value.detail)
    limpia.setattr(
        repo, "operaciones_en_curso", lambda *_: ["órdenes interbancarias en curso"]
    )
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_OPERACION"


@pytest.mark.parametrize(
    ("cierre", "codigo"),
    [
        (date(2026, 12, 28), None),
        (date(2026, 12, 29), "FECHA_CIERRE_FUTURA"),
        (date(2026, 11, 27), "FECHA_CIERRE_ANTIGUA"),
        (date(2026, 11, 28), None),
    ],
)
def test_fecha_de_cierre_acotada(cierre: date, codigo: str | None) -> None:
    fila = {"FechaCreacion": datetime(2020, 1, 1)}
    if codigo is None:
        aprobacion._exigir_fecha_cierre(cierre, fila, date(2026, 12, 28))
        return
    with pytest.raises(HTTPException) as error:
        aprobacion._exigir_fecha_cierre(cierre, fila, date(2026, 12, 28))
    assert _codigo(error) == codigo


@pytest.mark.parametrize("nuevo", [2, 1])
def test_segmento_que_no_llego_a_regir_no_invierte_vigencias(nuevo: int) -> None:
    """Baja que regía desde 2027-06 y al año siguiente se mantiene o sube."""
    motor = create_engine("sqlite:///:memory:")
    limites = {1: 80_000_000, 2: 20_000_000, 5: 0}
    with motor.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Organizacion"))
        conn.execute(
            text(
                "CREATE TABLE Organizacion.SegmentoEntidad (Anio, FechaCorte,"
                " ActivosCorte, Segmento, VigenteDesde, VigenteHasta, RegistradoPor)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Organizacion.LimiteSegmento"
                " (VigenteDesde, Segmento, ActivosDesde)"
            )
        )
        for numero, desde in limites.items():
            conn.execute(
                text(
                    "INSERT INTO Organizacion.LimiteSegmento"
                    " VALUES ('2019-08-02', :s, :d)"
                ),
                {"s": numero, "d": desde},
            )
        conn.execute(
            text(
                "INSERT INTO Organizacion.SegmentoEntidad VALUES"
                " (2026, '2025-12-31', 1, 2, '2027-06-01', NULL, 1)"
            )
        )
        activos = Decimal(90_000_000 if nuevo == 1 else 30_000_000)
        tabla = segmento._HISTORIAL
        previo = {"anio": 2026, "segmento": 2, "vigente_desde": date(2027, 6, 1)}
        consulta = MagicMock()
        consulta.mappings.return_value.one_or_none.return_value = previo
        ejecutar = conn.execute
        conn.execute = lambda s, *a: (  # type: ignore[method-assign]
            consulta
            if "UPDLOCK" in str(s.compile(dialect=mssql.dialect()))
            else _limites(s, ejecutar, *a)
        )
        fila = segmento.registrar(
            conn,
            anio=2027,
            fecha_corte=date(2026, 12, 31),
            activos=activos,
            segmento_ficha=None,
            usuario=1,
        )
        conn.execute = ejecutar  # type: ignore[method-assign]
        anterior = conn.execute(
            select(tabla.c.VigenteHasta).where(tabla.c.Anio == 2026)
        ).scalar_one()
    assert fila["vigente_desde"] == date(2027, 6, 1)
    assert str(anterior) == "2027-06-01"


def _limites(sentencia: Any, ejecutar: Any, *args: Any) -> Any:
    """SQLite devuelve las fechas como texto: los límites se leen como date."""
    resultado = ejecutar(sentencia, *args)
    if "LimiteSegmento" not in str(sentencia):
        return resultado
    filas = [
        {**f, "VigenteDesde": date.fromisoformat(f["VigenteDesde"])}
        for f in resultado.mappings()
    ]
    falso = MagicMock()
    falso.mappings.return_value = filas
    return falso
