"""PAR-I03.2 en una base desechable: series, regla por producto y feriados de la agencia.

Corre las funciones de los módulos con el rol de la aplicación sobre la migración real.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, NullPool, create_engine, text
from sqlalchemy.engine import URL

from app.modules.creditos import calendario_plan
from app.modules.parametros import series
from app.modules.parametros.calendario import (
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
    Regla,
)
from app.modules.productos import regla_calendario as reglas
from app.modules.productos.repository import regla_calendario_vigente
from tests.integration import test_par_i03_migracion_sql as base
from tests.sesion import USUARIO

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

HOY = date(2026, 12, 28)
SERIE = series.SerieNueva(
    codigo="TASA_PASIVA",
    nombre="Tasa pasiva referencial",
    unidad="PORCENTAJE",
    periodicidad="MENSUAL",
    fuente="Banco Central del Ecuador",
)


@contextmanager
def _aplicacion(admin: pyodbc.Connection, entidad: int) -> Iterator[Connection]:
    """Una conexión como las de la aplicación: su rol, su entidad y SQLAlchemy."""
    nombre = admin.execute("SELECT DB_NAME()").fetchval()
    url = URL.create("mssql+pyodbc", query={"odbc_connect": base._cadena(nombre)})
    with create_engine(url, poolclass=NullPool).connect() as conn:
        conn.execute(
            text("EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=:id"),
            {"id": entidad},
        )
        conn.execute(text("EXECUTE AS USER = 'aplicacion_prueba'"))
        conn.commit()
        yield conn
        conn.rollback()
        conn.execute(text("REVERT"))


def _preparar(admin: pyodbc.Connection) -> None:
    admin.execute(base._sql("up"))
    for esquema in ("Auditoria", "Organizacion"):
        admin.execute(f"CREATE SCHEMA {esquema}")
    admin.execute("""
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier NOT NULL, CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL);
        CREATE TABLE Organizacion.Agencia (IdAgencia char(3) NOT NULL, IdCiudad int NOT NULL);
        INSERT Organizacion.Agencia VALUES ('001', 170150), ('002', 90150);
        CREATE TABLE Contabilidad.FechaContable (
            Fecha date NOT NULL, EsFeriado bit NOT NULL, IdFeriado int NULL);
        GRANT INSERT ON Auditoria.EventoPendiente TO multientidad_aplicacion;
        GRANT SELECT ON Organizacion.Agencia TO multientidad_aplicacion;
        GRANT SELECT ON Contabilidad.FechaContable TO multientidad_aplicacion;
        GRANT SELECT ON Contabilidad.Feriado TO multientidad_aplicacion;
    """)


def _cargar(conn: Connection, valores: dict[str, str], **extra: Any) -> dict[str, int]:
    carga = series.CargaValores.model_validate(
        {"valores": [{"fecha": f, "valor": v} for f, v in valores.items()]} | extra
    )
    try:
        return series.cargar(conn, USUARIO, "127.0.0.1", SERIE.codigo, carga, HOY)
    finally:
        conn.rollback()


def _valores(
    conn: Connection,
    *,
    desde: date | None = None,
    historial: bool = False,
    pagina: int = 1,
    tamano: int = 25,
) -> tuple[list[tuple], int]:
    filas, total = series.valores(
        conn,
        SERIE.codigo,
        desde,
        None,
        historial=historial,
        pagina=pagina,
        tamano=tamano,
    )
    conn.rollback()
    return [
        (f["fecha"].isoformat(), f["valor"], f["revision"], f["vigente"]) for f in filas
    ], total


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return str(error.value.detail["code"])  # type: ignore[index]


def test_serie_cargada_corregida_y_separada_por_entidad(laboratorio):
    _preparar(laboratorio)
    with _aplicacion(laboratorio, 41) as conn:
        assert series.listar(conn) == []
        conn.rollback()
        series.crear(conn, USUARIO, "127.0.0.1", SERIE)
        with pytest.raises(HTTPException) as repetida:
            series.crear(conn, USUARIO, "127.0.0.1", SERIE)
        assert _codigo(repetida) == "SERIE_DUPLICADA"

        tres = {"2026-10-01": "7.1", "2026-11-01": "7.25", "2026-12-01": "7.4"}
        assert _cargar(conn, tres)["registrados"] == 3
        assert _cargar(conn, tres)["sin_cambios"] == 3

        # Un conflicto no deja registrada la fecha nueva de la misma carga
        otra = {"2026-12-01": "-0.12345678", "2026-12-28": "7.5"}
        with pytest.raises(HTTPException) as conflicto:
            _cargar(conn, otra)
        assert _codigo(conflicto) == "VALOR_YA_REGISTRADO"
        assert _valores(conn)[1] == 3

        assert _cargar(conn, otra, corregir=True) == {
            "registrados": 1,
            "corregidos": 1,
            "sin_cambios": 0,
        }
        assert _valores(conn, desde=date(2026, 12, 1)) == (
            [
                ("2026-12-28", Decimal("7.5"), 1, True),
                ("2026-12-01", Decimal("-0.12345678"), 2, True),
            ],
            2,
        )
        assert _valores(conn, historial=True, pagina=2, tamano=2) == (
            [
                ("2026-12-01", Decimal("7.4"), 1, False),
                ("2026-11-01", Decimal("7.25"), 1, True),
            ],
            5,
        )
        (unica,) = series.listar(conn)
        assert (unica["ultima_fecha"], unica["ultimo_valor"]) == (HOY, Decimal("7.5"))

    with _aplicacion(laboratorio, 42) as conn:
        assert series.listar(conn) == []
        with pytest.raises(HTTPException) as ajena:
            _valores(conn)
        assert _codigo(ajena) == "SERIE_NO_ENCONTRADA"
        conn.rollback()
        with pytest.raises(HTTPException) as ajena:
            _cargar(conn, {"2026-12-01": "1"}, corregir=True)
        assert _codigo(ajena) == "SERIE_NO_ENCONTRADA"
        # El mismo código es otra serie en otra cooperativa
        series.crear(conn, USUARIO, "127.0.0.1", SERIE)

    eventos = [
        json.loads(f.Contenido)
        for f in laboratorio.execute("SELECT Contenido FROM Auditoria.EventoPendiente")
    ]
    assert [e["codigo"] for e in eventos] == ["PAR_VALOR_REGISTRADO"] * 4


def _aprobar(conn: Connection, desde: str, **regla: Any) -> None:
    reglas.ProgramadorCalendario().aplicar(
        conn,
        reglas.objetivo_de(1),
        {"vigenciaDesde": desde, "baseDias": 360, "conteoMeses": "COMPLETOS"} | regla,
        "user_solicitante",
        7,
    )
    conn.commit()


def test_un_feriado_cantonal_mueve_el_vencimiento_segun_producto_y_agencia(
    laboratorio, monkeypatch
):
    """Criterio de #865, con el feriado y la regla leídos de la base."""
    _preparar(laboratorio)
    base._entidad(laboratorio, 41)
    # Miércoles 6 y jueves 7 de enero de 2027, solo en la ciudad de la agencia 001
    laboratorio.execute("""
        INSERT Contabilidad.Feriado
            (Nombre, FechaDesde, FechaHasta, FestivaNacional, FestivaLocal, IdCiudad)
        VALUES ('Fiesta local', '20270106', '20270107', 0, 1, 170150)
    """)
    monkeypatch.setattr(
        reglas.programacion,
        "subproducto",
        lambda *_: {
            "TipoProducto": "Credito",
            "NombreSubProducto": "Consumo",
            "NombreProducto": "Crédito",
        },
    )
    monkeypatch.setattr(reglas, "fecha_contable_vigente", lambda _: HOY)
    monkeypatch.setattr(reglas.parametros, "hoy", lambda: HOY)

    def vencimiento(conn: Connection, agencia: str, fecha: date = HOY) -> str:
        (periodo,) = calendario_plan.fechas(
            conn,
            regla_calendario_vigente(conn, 1, fecha),
            inicio=date(2026, 12, 6),
            primer_vencimiento=date(2027, 1, 6),
            plazo_meses=1,
            agencia=agencia,
        )
        return periodo.vencimiento.isoformat()

    with _aplicacion(laboratorio, 41) as conn:
        assert regla_calendario_vigente(conn, 1, HOY) == REGLA_BASE
        assert vencimiento(conn, "001") == "2027-01-06"
        conn.rollback()

        _aprobar(conn, "2026-12-28", desplazamiento="SIGUIENTE")
        assert vencimiento(conn, "001") == "2027-01-08"
        assert vencimiento(conn, "002") == "2027-01-06"
        assert vencimiento(conn, "001", date(2026, 12, 27)) == "2027-01-06"
        conn.rollback()

        # Corregir la misma fecha deja las dos y vale la segunda
        _aprobar(conn, "2026-12-28", desplazamiento="ANTERIOR")
        assert vencimiento(conn, "001") == "2027-01-05"
        assert [
            (f["revision"], f["desplazamiento"]) for f in reglas.filas(conn, 1)
        ] == [
            (1, "SIGUIENTE"),
            (2, "ANTERIOR"),
        ]
        conn.rollback()

        _aprobar(conn, "2027-02-01", desplazamiento="SIGUIENTE", conteoMeses="REALES")
        assert regla_calendario_vigente(conn, 1, date(2027, 2, 1)) == Regla(
            Desplazamiento.SIGUIENTE, 360, ConteoMeses.REALES
        )

    with _aplicacion(laboratorio, 42) as conn:
        assert reglas.filas(conn, 1) == []
        assert regla_calendario_vigente(conn, 1, HOY) == REGLA_BASE
