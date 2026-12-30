"""E4-05 (#2357) en una base desechable: el calendario contable de 2027.

Las tablas del calendario, sus reglas y sus funciones son las reales. La hora sale de una
tabla para que la prueba no dependa del día en que corre.
"""

import re
from datetime import date

import pyodbc
import pytest

from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_comunes_sql as comunes
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

MIGRACION = base.MIGRACION.with_name("202612301400_e405_calendario_2027")
VERIFICADOR = base.VERIFICADOR.with_name("verificar_calendario_2027.sql")
ESQUEMA = base.BACKEND / "tests/integration/boveda_schema.sql"
DISPARADOR = base.BACKEND / "tests/sql/e407_trg_PeriodoContable_Cierre.sql"
CORTE = base.BACKEND / "scripts/sql/ac02/001_corte_precision.up.sql"
MODIFICABLE = next(MIGRACION.parent.glob("202611302100_*.up.sql"))
TABLAS = ("FeriadoNacional", "Feriado", "FechaContable", "PeriodoContable")
OFICIALES = [
    ("Año Nuevo", "2027-01-01", "2027-01-01", None),
    ("Carnaval", "2027-02-08", "2027-02-09", None),
    ("Viernes Santo", "2027-03-26", "2027-03-26", None),
    ("Día del Trabajo", "2027-04-30", "2027-04-30", "2027-05-01"),
    ("Batalla de Pichincha", "2027-05-24", "2027-05-24", None),
    ("Primer Grito de Independencia", "2027-08-09", "2027-08-09", "2027-08-10"),
    ("Independencia de Guayaquil", "2027-10-08", "2027-10-08", "2027-10-09"),
    ("Independencia de Cuenca", "2027-11-01", "2027-11-01", "2027-11-03"),
    ("Día de los Difuntos", "2027-11-02", "2027-11-02", None),
    ("Navidad", "2027-12-25", "2027-12-25", None),
]


def _sql(extension: str) -> str:
    return MIGRACION.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


def _calendario_real(admin: pyodbc.Connection) -> None:
    """FechaContable y PeriodoContable como en la base: columnas, valores y reglas."""
    admin.execute("DROP TABLE Contabilidad.FechaContable")
    propias = re.compile(
        r"(CREATE|ALTER) TABLE \[Contabilidad\]\.\[(FechaContable|PeriodoContable)\]"
    )
    for lote in re.split(r"(?m)^GO\s*$", ESQUEMA.read_text(encoding="utf-8-sig")):
        if propias.match(lote.strip()):
            admin.execute(lote)
    for tabla, unico, columnas in (
        ("FechaContable", "UQ_FechaContable", "Fecha"),
        ("PeriodoContable", "UQ_PeriodoContable_AnioMes", "Anio, Mes"),
    ):
        admin.execute(f"""
            ALTER TABLE Contabilidad.{tabla} ADD IdEntidad smallint NOT NULL
                CONSTRAINT DF_{tabla}_IdEntidad DEFAULT (1);
            ALTER TABLE Contabilidad.{tabla} DROP CONSTRAINT {unico};
        """)
        admin.execute(f"""
            ALTER TABLE Contabilidad.{tabla}
                ADD CONSTRAINT {unico} UNIQUE (IdEntidad, {columnas});
            ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
                ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.{tabla},
                ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Contabilidad.{tabla};
        """)
    admin.execute("""
        ALTER TABLE Contabilidad.FechaContable ADD CONSTRAINT FK_FechaContable_Feriado
            FOREIGN KEY (IdFeriado, IdEntidad)
            REFERENCES Contabilidad.Feriado (IdFeriado, IdEntidad);
        ALTER TABLE Contabilidad.Feriado ADD
            CONSTRAINT CK_Feriado_Rango CHECK (FechaHasta >= FechaDesde),
            CONSTRAINT CK_Feriado_Traslado CHECK (
                EsTrasladado = 0 AND FechaOriginal IS NULL AND MotivoTraslado IS NULL
                OR EsTrasladado = 1 AND FechaOriginal IS NOT NULL
                   AND MotivoTraslado IS NOT NULL);
        CREATE TABLE Contabilidad.CierreDiario (
            IdFechaContable int NOT NULL, Estado varchar(10) NOT NULL);
        CREATE TABLE Contabilidad.AsientoContable (
            IdFechaContable int NOT NULL, FechaAsiento date NULL, Estado varchar(25) NULL);
        CREATE TABLE Contabilidad.Reloj (Ahora datetime2 NOT NULL);
        INSERT Contabilidad.Reloj VALUES ('2026-12-30T10:00:00');
    """)
    admin.execute(DISPARADOR.read_text(encoding="utf-8"))
    corte = CORTE.read_text(encoding="utf-8")
    admin.execute(corte.replace("ALTER FUNCTION", "CREATE FUNCTION", 1))
    funcion = re.search(
        r"CREATE OR ALTER FUNCTION Contabilidad\.fn_FechaModificable.*?AS r;",
        MODIFICABLE.read_text(encoding="utf-8"),
        re.DOTALL,
    )
    assert funcion
    asientos = """ OR EXISTS (SELECT 1 FROM Contabilidad.AsientoContable AS r
                               WHERE r.IdFechaContable = d.IdFechaContable)"""
    ahora = "SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time''"
    assert ahora in funcion[0]
    admin.execute(
        funcion[0]
        .replace("' + @movimientos + N'", asientos)
        .replace(ahora, "(SELECT Ahora FROM Contabilidad.Reloj)")
        .replace("''", "'")
    )


def _preparar(admin: pyodbc.Connection) -> None:
    """Las cooperativas 41 y 42 con 2026 completo; la 43 aún no tiene calendario."""
    admin.execute("""
        ALTER TABLE Contabilidad.Feriado ADD FechaOriginal date NULL,
            EsTrasladado bit NOT NULL DEFAULT 0, MotivoTraslado varchar(200) NULL,
            RegistradoPor int NOT NULL DEFAULT 7;
    """)
    calculo._preparar(admin)
    _calendario_real(admin)
    for cooperativa in (41, 42):
        base._entidad(admin, cooperativa)
        admin.execute(comunes._sql("up"))
        admin.execute(
            """
            DECLARE @e smallint = ?;
            INSERT Contabilidad.FechaContable
                (IdEntidad, Fecha, NumeroDiaSemana, NombreDiaSemana, EsFeriado, IdFeriado,
                 HoraCorte)
            SELECT @e, d.Fecha, s.Numero,
                   CHOOSE(s.Numero, N'Lunes', N'Martes', N'Miércoles', N'Jueves',
                          N'Viernes', N'Sábado', N'Domingo'),
                   CASE WHEN f.IdFeriado IS NULL THEN 0 ELSE 1 END, f.IdFeriado,
                   CASE WHEN @e = 41 THEN '19:00:00' ELSE '18:30:00' END
            FROM GENERATE_SERIES(0, 364) AS n
            CROSS APPLY (SELECT DATEADD(day, n.value, CONVERT(date, '20260101')) AS Fecha) AS d
            CROSS APPLY (SELECT DATEDIFF(day, '19000101', d.Fecha) % 7 + 1 AS Numero) AS s
            LEFT JOIN Contabilidad.Feriado AS f
                ON d.Fecha BETWEEN f.FechaDesde AND f.FechaHasta;
            INSERT Contabilidad.PeriodoContable (IdEntidad, Anio, Mes, Estado, FechaCierre, CerradoPor)
            SELECT @e, 2026, value, IIF(value < 12, 'CERRADO', 'ABIERTO'),
                   IIF(value < 12, SYSDATETIME(), NULL), IIF(value < 12, 7, NULL)
            FROM GENERATE_SERIES(1, 12);
            """,
            cooperativa,
        )


def _correr(admin: pyodbc.Connection, cooperativa: int, extension: str) -> None:
    base._entidad(admin, cooperativa)
    cursor = admin.execute(_sql(extension))
    # Un error posterior a un aviso solo aparece al pedir el resultado siguiente
    while cursor.nextset():
        pass


def _migrar(admin: pyodbc.Connection, extension: str = "up") -> None:
    for cooperativa in (41, 42, 43):
        _correr(admin, cooperativa, extension)


def _filas(admin: pyodbc.Connection, consulta: str) -> list[tuple]:
    return [tuple(f) for f in admin.execute(consulta).fetchall()]


def _foto(admin: pyodbc.Connection, anio: int | None = None) -> dict[tuple, list]:
    """Todo el calendario por cooperativa; con año, solo lo de ese año."""
    donde = {
        "FeriadoNacional": f"WHERE YEAR(FechaDesde) = {anio}",
        "Feriado": f"WHERE YEAR(FechaDesde) = {anio}",
        "FechaContable": f"WHERE Anio = {anio}",
        "PeriodoContable": f"WHERE Anio = {anio}",
    }
    foto = {}
    for cooperativa in (41, 42, 43):
        base._entidad(admin, cooperativa)
        for tabla in TABLAS:
            filtro = donde[tabla] if anio else ""
            foto[cooperativa, tabla] = _filas(
                admin, f"SELECT * FROM Contabilidad.{tabla} {filtro} ORDER BY 1"
            )
    return foto


def _fecha_contable(admin: pyodbc.Connection, momento: str) -> date | None:
    return admin.execute(
        """SELECT (SELECT Fecha FROM Contabilidad.FechaContable
                   WHERE IdFechaContable = Contabilidad.fn_IdFechaContable(?))""",
        momento,
    ).fetchval()


def _rechaza(admin: pyodbc.Connection, extension: str, texto: str) -> None:
    antes = _foto(admin)
    with pytest.raises(pyodbc.Error, match=texto):
        _correr(admin, 41, extension)
    assert _foto(admin) == antes


def test_carga_2027_en_cada_cooperativa_sin_tocar_2026(laboratorio):
    admin = laboratorio
    _preparar(admin)
    antes = _foto(admin)
    base._entidad(admin, 41)
    # El problema que resuelve: desde el corte del 31 no hay fecha contable
    assert _fecha_contable(admin, "2026-12-31T18:59:59") == date(2026, 12, 31)
    assert _fecha_contable(admin, "2026-12-31T19:00:00") is None

    _migrar(admin)
    assert _foto(admin, 2026) == antes
    cargado = _foto(admin)
    for cooperativa, corte in ((41, "19:00:00"), (42, "18:30:00")):
        base._entidad(admin, cooperativa)
        assert _filas(
            admin,
            """SELECT COUNT(*), CONVERT(char(10), MIN(Fecha), 23),
                      CONVERT(char(10), MAX(Fecha), 23), SUM(CONVERT(int, EsFeriado)),
                      SUM(CONVERT(int, EsDiaContable)), CONVERT(varchar(8), MIN(HoraCorte)),
                      CONVERT(varchar(8), MAX(HoraCorte))
               FROM Contabilidad.FechaContable WHERE Anio = 2027""",
        ) == [(365, "2027-01-01", "2027-12-31", 11, 251, corte, corte)]
        assert _filas(
            admin,
            """SELECT Mes, Estado FROM Contabilidad.PeriodoContable
               WHERE Anio = 2027 ORDER BY Mes""",
        ) == [(mes, "ABIERTO") for mes in range(1, 13)]
        assert (
            _filas(
                admin,
                """SELECT f.Nombre, CONVERT(char(10), f.FechaDesde, 23),
                      CONVERT(char(10), f.FechaHasta, 23), CONVERT(char(10), f.FechaOriginal, 23)
               FROM Contabilidad.Feriado AS f JOIN Contabilidad.FeriadoNacional AS n
                 ON n.IdFeriadoNacional = f.IdFeriadoNacional AND n.Nombre = f.Nombre
                AND n.RegistradoPor = 0 AND f.RegistradoPor = 0
               WHERE f.FechaDesde >= '20270101' ORDER BY f.FechaDesde""",
            )
            == OFICIALES
        )
        # Cada día feriado apunta al feriado que lo cubre
        assert _filas(
            admin,
            """SELECT COUNT(*) FROM Contabilidad.FechaContable AS d
               JOIN Contabilidad.Feriado AS f ON f.IdFeriado = d.IdFeriado
                AND d.Fecha BETWEEN f.FechaDesde AND f.FechaHasta
               WHERE d.Anio = 2027 AND d.EsFeriado = 1""",
        ) == [(11,)]
        assert _fecha_contable(admin, "2026-12-31T19:00:00") == date(2027, 1, 4)
        # Un traslado al viernes: del jueves en la noche se pasa al lunes
        assert _fecha_contable(admin, "2027-04-29T19:00:00") == date(2027, 5, 3)
        assert _fecha_contable(admin, "2027-12-31T10:00:00") == date(2027, 12, 31)
    assert all(not cargado[43, tabla] for tabla in TABLAS[1:])

    _migrar(admin)
    assert _foto(admin) == cargado


def test_el_verificador_resume_los_dos_anios(laboratorio):
    admin = laboratorio
    _preparar(admin)
    _migrar(admin)
    base._entidad(admin, 41)
    cursor = admin.execute(VERIFICADOR.read_text(encoding="utf-8"))
    anios = [tuple(f) for f in cursor.fetchall()]
    assert [(a[0], a[1], a[3], a[8], a[9]) for a in anios] == [
        (2026, 365, 1, 12, 1),
        (2027, 365, 11, 12, 12),
    ]
    assert cursor.nextset()
    feriados = [tuple(f) for f in cursor.fetchall()]
    assert [(f[0], f[5]) for f in feriados] == [
        ("Navidad", 1),
        *((nombre, 2 if nombre == "Carnaval" else 1) for nombre, *_ in OFICIALES),
    ]
    assert {f[4] for f in feriados} == {1}
    assert cursor.nextset()
    assert tuple(cursor.fetchone()) == (date(2026, 12, 31), date(2027, 1, 4))


def test_respeta_un_feriado_de_2027_ya_registrado(laboratorio):
    admin = laboratorio
    _preparar(admin)
    # Uno oficial con otro nombre y uno extraordinario que cruza el año
    for nombre, desde, hasta in (
        ("Viernes Santo 2027", "20270326", "20270326"),
        ("Puente", "20261231", "20270104"),
    ):
        base._entidad(admin, 41)
        admin.execute(
            """INSERT Contabilidad.FeriadoNacional (Nombre, FechaDesde, FechaHasta, RegistradoPor)
               VALUES (?, ?, ?, 28)""",
            *(nombre, desde, hasta),
        )
    base._entidad(admin, 41)
    # El puente se cruza con Año Nuevo: lo decide una persona
    _rechaza(admin, "up", "se cruza con el calendario oficial")
    admin.execute("""UPDATE Contabilidad.FeriadoNacional
                     SET FechaDesde = '20270104' WHERE Nombre = 'Puente'""")

    _migrar(admin)
    base._entidad(admin, 41)
    assert _filas(
        admin,
        """SELECT Nombre FROM Contabilidad.Feriado
           WHERE RegistradoPor = 28 ORDER BY FechaDesde""",
    ) == [("Puente",), ("Viernes Santo 2027",)]
    assert _filas(
        admin,
        "SELECT COUNT(*) FROM Contabilidad.FeriadoNacional WHERE FechaDesde >= '20270101'",
    ) == [(11,)]
    assert _fecha_contable(admin, "2026-12-31T19:00:00") == date(2027, 1, 5)

    # Al revertir se quedan los dos que registró una persona
    _migrar(admin, "down")
    base._entidad(admin, 41)
    assert _filas(
        admin,
        """SELECT Nombre FROM Contabilidad.FeriadoNacional
           WHERE FechaDesde >= '20270101' ORDER BY FechaDesde""",
    ) == [("Puente",), ("Viernes Santo 2027",)]


def test_se_detiene_si_el_calendario_no_esta_como_se_espera(laboratorio):
    admin = laboratorio
    _preparar(admin)
    base._entidad(admin, 41)
    admin.execute("DELETE Contabilidad.FechaContable WHERE Fecha = '20261231'")
    _rechaza(admin, "up", "no termina el 31 de diciembre de 2026")
    base._entidad(admin, 41)
    admin.execute("""INSERT Contabilidad.FechaContable
        (IdEntidad, Fecha, NumeroDiaSemana, NombreDiaSemana)
        VALUES (41, '20261231', 4, N'Jueves'), (41, '20270101', 5, N'Viernes')""")
    _rechaza(admin, "up", "está incompleto")


def test_se_revierte_mientras_2027_no_se_use(laboratorio):
    admin = laboratorio
    _preparar(admin)
    antes = _foto(admin)
    _migrar(admin)

    base._entidad(admin, 41)
    admin.execute("""INSERT Contabilidad.AsientoContable (IdFechaContable)
                     SELECT IdFechaContable FROM Contabilidad.FechaContable
                     WHERE Fecha = '20270105'""")
    _rechaza(admin, "down", "ya se usó")
    admin.execute("DELETE Contabilidad.AsientoContable")
    # Ya es la noche del 31: la fecha contable vigente está en 2027
    admin.execute("UPDATE Contabilidad.Reloj SET Ahora = '2026-12-31T19:00:00'")
    _rechaza(admin, "down", "ya se usó")
    admin.execute("UPDATE Contabilidad.Reloj SET Ahora = '2026-12-31T18:29:59'")

    # Los nacionales siguen mientras otra cooperativa los tenga
    _correr(admin, 41, "down")
    base._entidad(admin, 42)
    assert base._contar(admin, "Contabilidad.FeriadoNacional") == 11
    assert base._contar(admin, "Contabilidad.Feriado") == 11
    _migrar(admin, "down")
    assert _foto(admin) == antes
    _migrar(admin)
    base._entidad(admin, 41)
    assert _fecha_contable(admin, "2026-12-31T19:00:00") == date(2027, 1, 4)
