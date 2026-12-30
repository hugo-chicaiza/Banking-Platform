"""PAR-I03 (#865) en una base desechable: feriados nacionales e índices oficiales comunes.

Corre las funciones de los módulos con el rol de la aplicación, dos cooperativas y la
migración real. El calendario contable es el mínimo que esas funciones leen y escriben.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.database import entidad
from app.modules.parametros import comunes, feriados, series
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base
from tests.sesion import USUARIO

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

MIGRACION = base.MIGRACION.with_name("202612292000_par_i03_datos_comunes")
VERIFICADOR = base.VERIFICADOR.with_name("verificar_par_i03_comunes.sql")
COOPERATIVAS = [entidad.Entidad(41, "org_41"), entidad.Entidad(42, "org_42")]
FIN_DE_ANIO = feriados.FeriadoEntrada(
    nombre="Fin de año", fecha_desde=date(2026, 12, 31), fecha_hasta=date(2027, 1, 1)
)
IPC = series.SerieNueva(
    codigo="IPC",
    nombre="Índice de precios al consumidor",
    unidad="INDICE",
    periodicidad="MENSUAL",
    fuente="INEC",
    oficial=True,
)


def _sql(extension: str) -> str:
    return MIGRACION.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


def _preparar(admin: pyodbc.Connection) -> None:
    """La migración anterior y el calendario de cada cooperativa: del 29-dic al 2-ene."""
    admin.execute("""
        ALTER TABLE Contabilidad.Feriado ADD FechaOriginal date NULL,
            EsTrasladado bit NOT NULL DEFAULT 0, MotivoTraslado varchar(200) NULL,
            RegistradoPor int NOT NULL DEFAULT 7;
    """)
    calculo._preparar(admin)
    admin.execute("DROP TABLE Contabilidad.FechaContable")
    admin.execute("""
        CREATE TABLE Contabilidad.FechaContable (
            IdFechaContable int IDENTITY PRIMARY KEY,
            IdEntidad smallint NOT NULL
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            Fecha date NOT NULL, EsFeriado bit NOT NULL DEFAULT 0, IdFeriado int NULL,
            Cerrado bit NOT NULL DEFAULT 0,
            CONSTRAINT UQ_FechaContable UNIQUE (IdEntidad, Fecha),
            CONSTRAINT FK_FechaContable_Feriado FOREIGN KEY (IdFeriado, IdEntidad)
                REFERENCES Contabilidad.Feriado (IdFeriado, IdEntidad));
        INSERT Contabilidad.FechaContable (IdEntidad, Fecha)
        SELECT e.Id, DATEADD(day, d.N, '20261229')
        FROM (VALUES (41), (42)) AS e(Id) CROSS JOIN (VALUES (0),(1),(2),(3),(4)) AS d(N)
    """)
    admin.execute("""
        ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.FechaContable,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Contabilidad.FechaContable;
    """)
    # La fecha contable vigente es el 29
    admin.execute("""
        CREATE FUNCTION Contabilidad.fn_IdFechaContable (@FechaHora datetime2)
        RETURNS int AS BEGIN
            RETURN (SELECT IdFechaContable FROM Contabilidad.FechaContable
                    WHERE Fecha = '20261229'); END
    """)
    admin.execute("""
        CREATE FUNCTION Contabilidad.fn_FechaModificable (@Fecha date) RETURNS TABLE AS
        RETURN SELECT CONVERT(bit, CASE WHEN m.Motivo IS NULL THEN 1 ELSE 0 END) AS Modificable,
                      m.Motivo
        FROM (SELECT CASE
                WHEN NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE Fecha = @Fecha)
                    THEN 'FECHA_NO_ENCONTRADA'
                WHEN @Fecha <= '20261229' THEN 'FECHA_EN_CURSO'
                WHEN EXISTS (SELECT 1 FROM Contabilidad.FechaContable
                             WHERE Fecha = @Fecha AND Cerrado = 1) THEN 'DIA_CERRADO'
              END AS Motivo) AS m
    """)
    admin.execute("""
        GRANT SELECT, INSERT, UPDATE, DELETE ON Contabilidad.Feriado TO multientidad_aplicacion;
        GRANT SELECT, UPDATE ON Contabilidad.FechaContable TO multientidad_aplicacion;
        GRANT SELECT ON Contabilidad.fn_FechaModificable TO multientidad_aplicacion;
        GRANT EXECUTE ON Contabilidad.fn_IdFechaContable TO multientidad_aplicacion;
    """)


@pytest.fixture
def plataforma(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las dos cooperativas del registro y un administrador de plataforma."""
    monkeypatch.setattr(entidad, "_leer_registro", lambda: COOPERATIVAS)
    monkeypatch.setattr(comunes, "_nombre", lambda id_: f"Cooperativa {id_}")
    for modulo in (feriados, series):
        monkeypatch.setattr(modulo, "exigir_administrador_plataforma", lambda _: None)


@contextmanager
def _desde(admin: pyodbc.Connection, cooperativa: int) -> Iterator[Connection]:
    actual = next(c for c in COOPERATIVAS if c.id == cooperativa)
    with entidad.en_entidad(actual), calculo._aplicacion(admin, cooperativa) as conn:
        yield conn
        # Pase lo que pase, la conexión sigue en su cooperativa
        en_curso = "SELECT CONVERT(int, SESSION_CONTEXT(N'IdEntidad'))"
        assert conn.exec_driver_sql(en_curso).scalar() == cooperativa
        conn.rollback()


def _foto(admin: pyodbc.Connection) -> dict[int, tuple[list[str], list[int]]]:
    """Los feriados nacionales y los días marcados que ve cada cooperativa."""
    foto = {}
    for cooperativa in (41, 42):
        base._entidad(admin, cooperativa)
        nombres = admin.execute("""
            SELECT f.Nombre FROM Contabilidad.Feriado AS f
            JOIN Contabilidad.FeriadoNacional AS n
              ON n.IdFeriadoNacional = f.IdFeriadoNacional AND n.Nombre = f.Nombre
             AND n.FechaDesde = f.FechaDesde AND n.FechaHasta = f.FechaHasta
            ORDER BY f.FechaDesde""").fetchall()
        dias = admin.execute("""
            SELECT DAY(d.Fecha) FROM Contabilidad.FechaContable AS d
            JOIN Contabilidad.Feriado AS f ON f.IdFeriado = d.IdFeriado
            WHERE d.EsFeriado = 1 ORDER BY d.Fecha""").fetchall()
        foto[cooperativa] = ([n[0] for n in nombres], [d[0] for d in dias])
    return foto


def _verificar(
    admin: pyodbc.Connection,
) -> tuple[list[tuple], list[tuple], list[tuple]]:
    cursor = admin.execute(VERIFICADOR.read_text(encoding="utf-8"))
    partes = [[tuple(f) for f in cursor.fetchall()]]
    while cursor.nextset():
        partes.append([tuple(f) for f in cursor.fetchall()])
    tablas, piezas, diferencias = partes
    return [t[1:] for t in tablas], piezas, diferencias


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str, str]:
    detalle: Any = error.value.detail
    return error.value.status_code, detalle["code"], detalle["message"]


def test_la_migracion_enlaza_lo_cargado_y_se_puede_revertir(laboratorio):
    admin = laboratorio
    _preparar(admin)
    base._entidad(admin, 42)
    base._feriado(admin, 170150, nacional=False)

    for _ in range(2):
        admin.execute(_sql("up"))
        assert _foto(admin) == {41: (["Navidad"], []), 42: (["Navidad"], [])}
        assert base._contar(admin, "Contabilidad.FeriadoNacional") == 1
        # La 42 sigue viendo solo lo suyo: su copia y su feriado local
        assert base._contar(admin, "Contabilidad.Feriado") == 2
    tablas, piezas, diferencias = _verificar(admin)
    assert tablas == [
        ("Contabilidad", "FeriadoNacional", "Común", 0, 0),
        ("Parametros", "SerieOficial", "Común", 0, 0),
        ("Parametros", "SerieOficialValor", "Común", 0, 0),
    ]
    assert [vigente for _, vigente in piezas] == [1, 1, 1, 1]
    assert diferencias == []

    for _ in range(2):
        admin.execute(_sql("down"))
        assert base._contar(admin, "Contabilidad.Feriado") == 2
    admin.execute(_sql("up"))
    assert _foto(admin) == {41: (["Navidad"], []), 42: (["Navidad"], [])}


def test_la_migracion_se_detiene_si_dos_cooperativas_no_coinciden(laboratorio):
    admin = laboratorio
    _preparar(admin)
    base._entidad(admin, 42)
    admin.execute("UPDATE Contabilidad.Feriado SET FechaHasta='20261226'")

    with pytest.raises(pyodbc.Error, match="58073"):
        admin.execute(_sql("up"))

    # No queda nada a medias, y el filtro sigue puesto
    assert (
        admin.execute(
            "SELECT COL_LENGTH('Contabilidad.Feriado', 'IdFeriadoNacional')"
        ).fetchval()
        is None
    )
    assert base._contar(admin, "Contabilidad.Feriado") == 1
    admin.execute("UPDATE Contabilidad.Feriado SET FechaHasta='20261225'")
    admin.execute(_sql("up"))


def test_la_reversion_no_pierde_datos(laboratorio):
    admin = laboratorio
    _preparar(admin)
    admin.execute(_sql("up"))
    admin.execute("""
        INSERT Contabilidad.FeriadoNacional (Nombre, FechaDesde, FechaHasta, RegistradoPor)
        VALUES ('Sin copia', '20270501', '20270501', 7)
    """)
    with pytest.raises(pyodbc.Error, match="58075"):
        admin.execute(_sql("down"))
    base._entidad(admin, 41)
    assert base._contar(admin, "Contabilidad.Feriado") == 1

    admin.execute("DELETE Contabilidad.FeriadoNacional WHERE Nombre='Sin copia'")
    admin.execute("""
        INSERT Parametros.SerieOficial (Codigo, Nombre, Unidad, Periodicidad, Fuente)
        VALUES ('IPC', N'Índice', 'INDICE', 'MENSUAL', N'INEC')
    """)
    with pytest.raises(pyodbc.Error, match="58075"):
        admin.execute(_sql("down"))
    assert base._contar(admin, "Parametros.SerieOficial") == 1


@pytest.mark.usefixtures("plataforma")
def test_un_nacional_queda_en_las_dos_o_en_ninguna(laboratorio):
    admin = laboratorio
    _preparar(admin)
    # Sin la migración, cada cooperativa registra los suyos, como hasta ahora
    with _desde(admin, 41) as conn:
        propio = feriados.crear(conn, USUARIO, 7, "127.0.0.1", FIN_DE_ANIO)
        feriados.eliminar(conn, USUARIO, "127.0.0.1", propio["id_feriado"])
    admin.execute(_sql("up"))
    inicial = _foto(admin)

    # La 42 ya cerró el 31: no queda ni en la 41, donde sí cabía
    base._entidad(admin, 42)
    cerrar = "UPDATE Contabilidad.FechaContable SET Cerrado=? WHERE Fecha='20261231'"
    admin.execute(cerrar, True)
    with _desde(admin, 41) as conn, pytest.raises(HTTPException) as error:
        feriados.crear(conn, USUARIO, 7, "127.0.0.1", FIN_DE_ANIO)
    estado, codigo, mensaje = _codigo(error)
    assert (estado, codigo) == (409, "OTRA_COOPERATIVA_LO_IMPIDE")
    assert mensaje.startswith("Cooperativa 42: ")
    assert _foto(admin) == inicial
    assert base._contar(admin, "Contabilidad.FeriadoNacional") == 1

    base._entidad(admin, 42)
    admin.execute(cerrar, False)
    with _desde(admin, 41) as conn:
        alta = feriados.crear(conn, USUARIO, 7, "127.0.0.1", FIN_DE_ANIO)
        assert [f["nombre"] for f in feriados.listar(conn, 2026)] == [
            "Navidad",
            "Fin de año",
        ]
        conn.rollback()
    dos = ["Navidad", "Fin de año"]
    assert _foto(admin) == {41: (dos, [31, 1]), 42: (dos, [31, 1])}

    # Desde la otra cooperativa se cambia por su propio número
    base._entidad(admin, 42)
    suyo = admin.execute(
        "SELECT IdFeriado FROM Contabilidad.Feriado WHERE Nombre='Fin de año'"
    ).fetchval()
    assert suyo != alta["id_feriado"]
    parche = feriados.FeriadoParche(
        fecha_desde=date(2026, 12, 30), fecha_hasta=date(2026, 12, 30)
    )
    with _desde(admin, 42) as conn:
        feriados.editar(conn, USUARIO, "127.0.0.1", suyo, parche)
    assert _foto(admin) == {41: (dos, [30]), 42: (dos, [30])}
    with _desde(admin, 42) as conn, pytest.raises(HTTPException) as error:
        feriados.editar(conn, USUARIO, "127.0.0.1", alta["id_feriado"], parche)
    assert _codigo(error)[:2] == (404, "FERIADO_NO_ENCONTRADO")

    with _desde(admin, 41) as conn:
        feriados.eliminar(conn, USUARIO, "127.0.0.1", alta["id_feriado"])
    assert _foto(admin) == inicial
    assert base._contar(admin, "Contabilidad.FeriadoNacional") == 1


@pytest.mark.usefixtures("plataforma")
def test_un_nacional_convive_con_uno_local_del_mismo_nombre(laboratorio):
    admin = laboratorio
    _preparar(admin)
    admin.execute(_sql("up"))
    base._entidad(admin, 42)
    admin.execute("""
        INSERT Contabilidad.Feriado
            (Nombre, FechaDesde, FechaHasta, FestivaNacional, FestivaLocal, IdCiudad)
        VALUES ('Fin de año', '20261231', '20261231', 0, 1, 170150)
    """)

    with _desde(admin, 41) as conn:
        feriados.crear(conn, USUARIO, 7, "127.0.0.1", FIN_DE_ANIO)

    assert _foto(admin)[42] == (["Navidad", "Fin de año"], [31, 1])
    base._entidad(admin, 42)
    assert base._contar(admin, "Contabilidad.Feriado") == 3


@pytest.mark.usefixtures("plataforma")
def test_una_serie_oficial_es_la_misma_para_las_dos(laboratorio):
    admin = laboratorio
    _preparar(admin)
    admin.execute(_sql("up"))
    propia = calculo.SERIE.model_copy(update={"codigo": "TASA_INTERNA"})
    with _desde(admin, 42) as conn:
        series.crear(conn, USUARIO, "127.0.0.1", propia)

    with _desde(admin, 41) as conn:
        series.crear(conn, USUARIO, "127.0.0.1", IPC)
        for valor in ("104.5", "104.7"):  # la segunda corrige a la primera
            carga = series.CargaValores.model_validate(
                {
                    "valores": [{"fecha": "2026-11-30", "valor": valor}],
                    "corregir": valor == "104.7",
                }
            )
            series.cargar(conn, USUARIO, "127.0.0.1", "IPC", carga, calculo.HOY)
        assert [(s["codigo"], s["oficial"]) for s in series.listar(conn)] == [
            ("IPC", True)
        ]
        conn.rollback()
        # El código de una serie propia de la otra no se puede usar para una oficial
        with pytest.raises(HTTPException) as error:
            repetida = IPC.model_copy(update={"codigo": "TASA_INTERNA"})
            series.crear(conn, USUARIO, "127.0.0.1", repetida)
        assert _codigo(error)[:2] == (409, "OTRA_COOPERATIVA_LO_IMPIDE")
        assert _codigo(error)[2].startswith("Cooperativa 42: ")

    with _desde(admin, 42) as conn:
        assert {s["codigo"]: s["oficial"] for s in series.listar(conn)} == {
            "IPC": True,
            "TASA_INTERNA": False,
        }
        filas, total = series.valores(
            conn, "IPC", None, None, historial=True, pagina=1, tamano=25
        )
        assert (total, [str(f["valor"]) for f in filas][:1]) == (2, ["104.70000000"])
        conn.rollback()
        with pytest.raises(HTTPException) as error:
            series.crear(
                conn, USUARIO, "127.0.0.1", IPC.model_copy(update={"oficial": False})
            )
        assert _codigo(error)[:2] == (409, "SERIE_DUPLICADA")
        # Lo publicado no se reescribe: el rol de la aplicación solo lee y agrega
        with pytest.raises(Exception, match="permission was denied"):
            conn.exec_driver_sql("UPDATE Parametros.SerieOficialValor SET Valor=1")
        conn.rollback()
