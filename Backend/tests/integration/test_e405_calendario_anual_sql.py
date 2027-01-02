"""E4-05 (#2357) en una base desechable: generar 2028 con el código de la aplicación.

Parte del calendario que deja la migración de 2027 y usa el rol y el aislamiento reales.
"""

from datetime import date

import pyodbc
import pytest
from fastapi import HTTPException

from app.core.security import audit
from app.modules.contabilidad import calendario_anual
from tests.integration import test_e405_calendario_2027_sql as anterior
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base
from tests.sesion import USUARIO

pytestmark = anterior.pytestmark
laboratorio = base.laboratorio


def _preparar(admin: pyodbc.Connection) -> None:
    anterior._preparar(admin)
    anterior._migrar(admin)
    for tabla in ("FechaContable", "PeriodoContable"):
        # Como en la base (AIS-01): la cooperativa sale del contexto de la sesión
        admin.execute(f"""
            ALTER TABLE Contabilidad.{tabla} DROP CONSTRAINT DF_{tabla}_IdEntidad;
            ALTER TABLE Contabilidad.{tabla} ADD CONSTRAINT DF_{tabla}_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))) FOR IdEntidad;
        """)
    admin.execute("""
        GRANT SELECT, INSERT ON Contabilidad.FechaContable TO multientidad_aplicacion;
        GRANT SELECT, INSERT ON Contabilidad.PeriodoContable TO multientidad_aplicacion;
    """)


def _feriado(admin: pyodbc.Connection, nombre: str, desde: str, hasta: str) -> None:
    """Como lo registra E1-11: el nacional común y su copia en cada cooperativa."""
    admin.execute(
        """INSERT Contabilidad.FeriadoNacional (Nombre, FechaDesde, FechaHasta, RegistradoPor)
           VALUES (?, ?, ?, 28)""",
        *(nombre, desde, hasta),
    )
    for cooperativa in (41, 42):
        base._entidad(admin, cooperativa)
        admin.execute(
            """INSERT Contabilidad.Feriado (IdEntidad, Nombre, FechaDesde, FechaHasta,
                   FestivaNacional, FestivaLocal, RegistradoPor, IdFeriadoNacional)
               SELECT ?, Nombre, FechaDesde, FechaHasta, 1, 0, RegistradoPor, IdFeriadoNacional
               FROM Contabilidad.FeriadoNacional WHERE FechaDesde = ?""",
            *(cooperativa, desde),
        )


def _generar(admin: pyodbc.Connection, cooperativa: int, anio: int = 2028):
    with calculo._aplicacion(admin, cooperativa) as conn:
        return calendario_anual.generar(conn, USUARIO, "127.0.0.1", anio)


def test_genera_2028_solo_en_la_cooperativa_que_lo_pide(laboratorio, monkeypatch):
    monkeypatch.setattr(audit, "registrar", lambda _evento: None)
    admin = laboratorio
    _preparar(admin)
    with pytest.raises(HTTPException) as sin_feriados:
        _generar(admin, 41)
    assert calculo._codigo(sin_feriados) == "FERIADOS_SIN_REGISTRAR"

    _feriado(admin, "Año Nuevo", "20280101", "20280101")
    _feriado(admin, "Carnaval", "20280228", "20280229")
    antes = anterior._foto(admin)

    hecho = _generar(admin, 42)

    # 366 días: 260 de lunes a viernes menos los dos de Carnaval (Año Nuevo es sábado)
    assert hecho.model_dump() == {
        "anio": 2028,
        "dias": 366,
        "dias_contables": 258,
        "dias_feriados": 3,
        "periodos": 12,
    }
    despues = anterior._foto(admin)
    assert {c for c in antes if antes[c] != despues[c]} == {
        (42, "FechaContable"),
        (42, "PeriodoContable"),
    }
    base._entidad(admin, 42)
    assert anterior._filas(
        admin,
        """SELECT MIN(Fecha), MAX(Fecha), CONVERT(varchar(8), MIN(HoraCorte)),
                  CONVERT(varchar(8), MAX(HoraCorte))
           FROM Contabilidad.FechaContable WHERE Anio = 2028""",
    ) == [(date(2028, 1, 1), date(2028, 12, 31), "18:30:00", "18:30:00")]
    assert anterior._filas(
        admin,
        """SELECT d.Fecha, d.NombreDiaSemana, f.Nombre
           FROM Contabilidad.FechaContable AS d
           JOIN Contabilidad.Feriado AS f ON f.IdFeriado = d.IdFeriado
           WHERE d.Anio = 2028 AND d.EsFeriado = 1 ORDER BY d.Fecha""",
    ) == [
        (date(2028, 1, 1), "Sábado", "Año Nuevo"),
        (date(2028, 2, 28), "Lunes", "Carnaval"),
        (date(2028, 2, 29), "Martes", "Carnaval"),
    ]
    assert anterior._fecha_contable(admin, "2027-12-31T18:30:00") == date(2028, 1, 3)
    assert anterior._fecha_contable(admin, "2028-02-25T18:30:00") == date(2028, 3, 1)

    with pytest.raises(HTTPException) as repetido:
        _generar(admin, 42)
    assert calculo._codigo(repetido) == "CALENDARIO_EXISTENTE"
    with pytest.raises(HTTPException) as sin_base:
        _generar(admin, 43)
    assert calculo._codigo(sin_base) == "CALENDARIO_SIN_BASE"
    assert anterior._foto(admin) == despues
