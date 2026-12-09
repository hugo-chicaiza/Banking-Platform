"""CAJ-10 / E7-03 contra SQL Server local: series según CAJ_SERIES_DENOMINACIONES.

Cada escenario aplica 202612091800 dentro de una transacción que se revierte: el
laboratorio queda como estaba. Cubre la versión con 50/100 fijos (regresión del problema),
la política vigente por fecha y agencia, el catálogo como única fuente, la coherencia con
el desglose (E7-08), la reversión, la validación de E0-09, los scripts de configuración
del depósito y el verificador de solo lectura.
"""

import os
import re
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import traducir_error_bd
from app.modules.caja import service
from app.modules.caja.schemas import Desglose
from app.modules.parametros import general
from tests.integration.test_autorizador_sql_local import aplicar
from tests.integration.test_persona_ventanilla_sql_local import motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

RAIZ = Path(__file__).resolve().parents[2]
MIGRACION = RAIZ / "migrations/cooperativa/202612091800_caj10_series_parametrizadas"
SCRIPTS = RAIZ / "scripts/sql"
MARCA = "CAJ10_SERIES_PARAMETRIZADAS"
ACTOR = "user_e703_laboratorio"


def definicion(conn: Connection) -> str:
    return str(
        conn.scalar(
            text(
                "SELECT OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))"
            )
        )
    )


def en_transaccion(prueba: Callable[[Connection], Any], *, migrar: bool = True) -> Any:
    """Una transacción por escenario: XACT_ABORT condena la transacción ante un THROW."""
    with motor().connect() as conn:
        tx = conn.begin()
        try:
            if migrar:
                aplicar(conn, Path(f"{MIGRACION}.up.sql"))
            return prueba(conn)
        finally:
            if tx.is_active:
                tx.rollback()


def deposito_con_desglose(conn: Connection) -> dict[str, Any]:
    """Depósito completado del laboratorio con su desglose de billetes (E7-08)."""
    fila = (
        conn.execute(
            text("""
            SELECT TOP (1) t.IdTransaccion, t.Monto, CONVERT(date, t.FechaHoraSistema) AS Fecha,
                   j.IdAgencia, p.IdDenominacion, p.Cantidad, d.Valor
            FROM Transacciones.Transaccion t
            JOIN Caja.JornadasCaja j ON j.IdJornadaCaja = t.IdJornadaCaja
            JOIN Caja.MovimientosCaja m ON m.IdTransaccion = t.IdTransaccion
            JOIN Caja.MovimientoCajaDenominacion p ON p.IdMovimientoCaja = m.IdMovimientoCaja
            JOIN Catalogo.Denominacion d ON d.IdDenominacion = p.IdDenominacion
            WHERE t.TipoTransaccion = 'Deposito' AND t.Estado = 'Completada'
              AND d.TipoPieza = 'Billete' AND d.Estado = 'A' AND p.Cantidad >= 2
              AND NOT EXISTS (SELECT 1 FROM Boveda.BilleteSerie b
                              WHERE b.IdTransaccion = t.IdTransaccion)
              AND (SELECT COUNT(*) FROM Caja.MovimientoCajaDenominacion x
                   WHERE x.IdMovimientoCaja = m.IdMovimientoCaja) = 1
            ORDER BY t.IdTransaccion DESC
            """)
        )
        .mappings()
        .first()
    )
    if fila is None:
        pytest.skip("El laboratorio no tiene un depósito con desglose de un billete.")
    return dict(fila)


def politica(conn: Connection, valor: str, agencia: str | None = None) -> None:
    """Valor de CAJ_SERIES_DENOMINACIONES desde 2020 en el alcance dado (cierra el previo)."""
    conn.execute(
        text("""
        UPDATE v SET Estado = 'C'
        FROM Parametros.ParametroValor v
        JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
        WHERE p.Clave = 'CAJ_SERIES_DENOMINACIONES'
          AND (v.IdAgencia = :agencia OR (v.IdAgencia IS NULL AND :agencia IS NULL))
        """),
        {"agencia": agencia},
    )
    conn.execute(
        text("""
        INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde)
        SELECT IdParametro, :agencia, :valor, '20200101' FROM Parametros.Parametro
        WHERE Clave = 'CAJ_SERIES_DENOMINACIONES'
        """),
        {"agencia": agencia, "valor": valor},
    )


def registrar(
    conn: Connection, id_tx: int, id_denominacion: int, series: list[str]
) -> None:
    conn.execute(
        text("""
        EXEC Boveda.usp_RegistrarSeriesBilletes @IdTransaccion = :tx,
             @IdDenominacion = :den, @CantidadDeclarada = :cantidad, @SeriesJson = :json
        """),
        {
            "tx": id_tx,
            "den": id_denominacion,
            "cantidad": len(series),
            "json": "[" + ",".join(f'"{s}"' for s in series) + "]",
        },
    )


def codigo_sql(conn: Connection, accion: Callable[[], None]) -> tuple[int, str]:
    with pytest.raises(DBAPIError) as error:
        accion()
    http = traducir_error_bd(error.value)
    numero = re.findall(r"\((5\d{4})\) \(SQL", str(error.value.orig))
    return int(numero[0]), cast(dict[str, str], http.detail)["code"]


def facial(valor: object) -> str:
    return f"{valor:.2f}"


@pytest.fixture(scope="module")
def deposito() -> Iterator[dict[str, Any]]:
    yield en_transaccion(deposito_con_desglose, migrar=False)


# --- Problema original y migración ------------------------------------------------------


def test_version_actual_tiene_valores_fijos_y_rechaza_la_politica(
    deposito: dict[str, Any],
) -> None:
    """Regresión del hallazgo: con 50/100 fijos, la política vigente no se puede cumplir."""

    def escenario(conn: Connection) -> None:
        assert "NOT IN (50.00, 100.00)" in definicion(conn)
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        numero, _ = codigo_sql(
            conn,
            lambda: registrar(
                conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0001"]
            ),
        )
        assert numero == 51206

    en_transaccion(escenario, migrar=False)


AZURE = "8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624"
LABORATORIO = "3FD641B5B6DD215DA2FBC71435B1F3E20686518E37AEC81B630D263788D351C9"
NUEVA = "F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C"
ENCABEZADO = "[Boveda].[usp_RegistrarSeriesBilletes]"


def huella(conn: Connection) -> str:
    """SHA-256 de la definición sin CR, como la calculan la migración y los verificadores."""
    return str(
        conn.scalar(
            text("""
            SELECT CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
                REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')),
                        NCHAR(13), N''))), 2)
            """)
        )
    )


def anterior_registrada(conn: Connection) -> str | None:
    valor = conn.scalar(
        text("""
        SELECT CONVERT(char(64), value) FROM sys.extended_properties
        WHERE class = 1 AND minor_id = 0 AND name = N'CAJ10_DefinicionAnterior'
          AND major_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')
        """)
    )
    return None if valor is None else str(valor)


def instalar(conn: Connection, definicion_: str) -> None:
    """Instala un texto como el procedimiento (CREATE ... pasa a CREATE OR ALTER)."""
    sql = definicion_.replace("CREATE   PROCEDURE", "CREATE OR ALTER PROCEDURE", 1)
    conn.exec_driver_sql("EXEC sys.sp_executesql ?", (sql,))


def como_azure(conn: Connection) -> str:
    """La definición de Azure: la del laboratorio con el encabezado sin corchetes y sin el
    salto de línea final que agrega el script generado por SSMS. Misma lógica."""
    original = definicion(conn)
    assert huella(conn) == LABORATORIO and ENCABEZADO in original
    assert original.endswith("END;\n")
    azure = original.replace(ENCABEZADO, "Boveda.usp_RegistrarSeriesBilletes", 1)
    instalar(conn, azure.removesuffix("\n"))
    assert huella(conn) == AZURE
    return definicion(conn)


@pytest.mark.parametrize("version", ["laboratorio", "azure"])
def test_migracion_idempotente_y_reversible_a_la_original_exacta(version: str) -> None:
    def escenario(conn: Connection) -> None:
        original = como_azure(conn) if version == "azure" else definicion(conn)
        esperada = AZURE if version == "azure" else LABORATORIO
        aplicar(conn, Path(f"{MIGRACION}.up.sql"))
        firma = (
            conn.execute(
                text("""
            SELECT name FROM sys.parameters
            WHERE object_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')
            ORDER BY parameter_id
            """)
            )
            .scalars()
            .all()
        )
        assert firma == [
            "@IdTransaccion",
            "@IdDenominacion",
            "@CantidadDeclarada",
            "@SeriesJson",
        ]
        nueva = definicion(conn)
        assert MARCA in nueva and "50.00" not in nueva and "100.00" not in nueva
        assert (huella(conn), anterior_registrada(conn)) == (NUEVA, esperada)
        aplicar(conn, Path(f"{MIGRACION}.up.sql"))  # segunda vez: sin cambios
        assert definicion(conn) == nueva and anterior_registrada(conn) == esperada
        aplicar(conn, Path(f"{MIGRACION}.down.sql"))
        # Exactamente la original de esa base, y sin la propiedad.
        assert definicion(conn).replace("\r", "") == original.replace("\r", "")
        assert (huella(conn), anterior_registrada(conn)) == (esperada, None)
        aplicar(conn, Path(f"{MIGRACION}.down.sql"))  # ya es la original: no hace nada
        assert huella(conn) == esperada
        aplicar(conn, Path(f"{MIGRACION}.up.sql"))
        assert definicion(conn) == nueva

    en_transaccion(escenario, migrar=False)


@pytest.mark.parametrize(
    "cambio",
    [
        # Otra lógica, sin valores fijos.
        lambda d: (
            "CREATE   PROCEDURE Boveda.usp_RegistrarSeriesBilletes @IdTransaccion bigint, "
            "@IdDenominacion int, @CantidadDeclarada int, @SeriesJson nvarchar(max) AS RETURN 0;"
        ),
        # Conserva los valores fijos pero no es ninguna versión reconocida.
        lambda d: d.replace("SET NOCOUNT ON;", "SET NOCOUNT ON; -- cambio local", 1),
    ],
    ids=["otra_logica", "fijos_modificada"],
)
def test_migracion_se_detiene_ante_una_version_desconocida(
    cambio: Callable[[str], str],
) -> None:
    def escenario(conn: Connection) -> None:
        instalar(conn, cambio(definicion(conn)))
        assert huella(conn) not in (AZURE, LABORATORIO, NUEVA)
        # El THROW ocurre antes de cualquier cambio (y XACT_ABORT revierte esta transacción).
        with pytest.raises(DBAPIError, match="57712"):
            aplicar(conn, Path(f"{MIGRACION}.up.sql"))

    en_transaccion(escenario, migrar=False)


def test_reversion_se_detiene_sin_saber_la_original_o_ante_otra_version() -> None:
    def sin_propiedad(conn: Connection) -> None:
        conn.exec_driver_sql(
            "EXEC sys.sp_dropextendedproperty @name = N'CAJ10_DefinicionAnterior', "
            "@level0type = N'SCHEMA', @level0name = N'Boveda', "
            "@level1type = N'PROCEDURE', @level1name = N'usp_RegistrarSeriesBilletes'"
        )
        with pytest.raises(DBAPIError, match="57708"):
            aplicar(conn, Path(f"{MIGRACION}.down.sql"))

    def modificada(conn: Connection) -> None:
        instalar(
            conn, definicion(conn).replace("SET NOCOUNT ON;", "SET NOCOUNT ON; --", 1)
        )
        with pytest.raises(DBAPIError, match="57705"):
            aplicar(conn, Path(f"{MIGRACION}.down.sql"))

    en_transaccion(sin_propiedad)
    en_transaccion(modificada)


def test_migracion_exige_confirmar_la_base() -> None:
    def escenario(conn: Connection) -> None:
        conn.exec_driver_sql(
            "EXEC sys.sp_set_session_context N'migration_database', N'otra'"
        )
        with pytest.raises(DBAPIError, match="57710"):
            conn.exec_driver_sql(
                Path(f"{MIGRACION}.up.sql").read_text(encoding="utf-8")
            )

    en_transaccion(escenario, migrar=False)


# --- Política vigente y catálogo --------------------------------------------------------


def test_registra_series_de_la_denominacion_configurada(
    deposito: dict[str, Any],
) -> None:
    def escenario(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        registrar(
            conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0001"]
        )
        registrar(
            conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0002"]
        )
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Boveda.BilleteSerie WHERE IdTransaccion = :tx"
                ),
                {"tx": deposito["IdTransaccion"]},
            )
            == 2
        )
        # El servicio llega a la misma conclusión con la misma fecha y agencia.
        assert service._denominaciones_con_serie(
            conn,
            [Desglose(id_denominacion=deposito["IdDenominacion"], cantidad=1)],
            deposito["Fecha"],
            deposito["IdAgencia"].strip(),
        ) == [deposito["IdDenominacion"]]

    en_transaccion(escenario)


@pytest.mark.parametrize(
    ("valor_global", "valor_agencia", "numero", "codigo"),
    [
        (None, None, 51213, "DENOMINACION_SIN_SERIE"),  # sin política vigente
        ("[]", None, 51213, "DENOMINACION_SIN_SERIE"),  # lista vacía: ninguna
        ("OTRO", None, 51213, "DENOMINACION_SIN_SERIE"),  # otro billete activo
        ("PROPIO", "OTRO", 51213, "DENOMINACION_SIN_SERIE"),  # la agencia prevalece
        ('["7.00"]', None, 51212, "CONFIGURACION_INCOMPLETA"),  # no es billete
        ('["PROPIO","abc"]', None, 51212, "CONFIGURACION_INCOMPLETA"),
        ('"PROPIO"', None, 51212, "CONFIGURACION_INCOMPLETA"),  # no es lista
    ],
)
def test_politica_vigente_decide_la_denominacion(
    deposito: dict[str, Any],
    valor_global: str | None,
    valor_agencia: str | None,
    numero: int,
    codigo: str,
) -> None:
    def escenario(conn: Connection) -> None:
        propio = facial(deposito["Valor"])
        otro = conn.scalar(
            text("""
            SELECT TOP (1) Valor FROM Catalogo.Denominacion
            WHERE TipoPieza = 'Billete' AND Estado = 'A' AND IdDenominacion <> :id
            """),
            {"id": deposito["IdDenominacion"]},
        )
        if otro is None:
            conn.execute(
                text(
                    "INSERT Catalogo.Denominacion (TipoPieza, Valor, Descripcion, Estado) "
                    "VALUES ('Billete', 997.00, 'Billete ficticio E703', 'A')"
                )
            )
            otro = 997

        def sustituir(valor: str) -> str:
            valor = valor.replace("PROPIO", propio).replace("OTRO", facial(otro))
            return valor if valor.startswith(("[", '"')) else f'["{valor}"]'

        if valor_global is not None:
            politica(conn, sustituir(valor_global))
        if valor_agencia is not None:
            politica(conn, sustituir(valor_agencia), deposito["IdAgencia"])
        assert codigo_sql(
            conn,
            lambda: registrar(
                conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0001"]
            ),
        ) == (numero, codigo)

    en_transaccion(escenario)


def test_politica_por_agencia_permite_lo_que_el_global_no(
    deposito: dict[str, Any],
) -> None:
    def escenario(conn: Connection) -> None:
        politica(conn, "[]")
        politica(conn, f'["{facial(deposito["Valor"])}"]', deposito["IdAgencia"])
        registrar(
            conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0001"]
        )

    en_transaccion(escenario)


def test_politica_vigente_es_la_de_la_fecha_de_la_operacion(
    deposito: dict[str, Any],
) -> None:
    """Una política que empieza después del depósito no lo alcanza."""

    def escenario(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        conn.execute(
            text("""
            UPDATE v SET VigenciaDesde = DATEADD(day, 1, :fecha)
            FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
            WHERE p.Clave = 'CAJ_SERIES_DENOMINACIONES' AND v.Estado = 'A'
            """),
            {"fecha": deposito["Fecha"]},
        )
        assert (
            codigo_sql(
                conn,
                lambda: registrar(
                    conn,
                    deposito["IdTransaccion"],
                    deposito["IdDenominacion"],
                    ["LAB0001"],
                ),
            )[0]
            == 51213
        )

    en_transaccion(escenario)


def test_denominacion_inactiva_o_moneda_no_registra(deposito: dict[str, Any]) -> None:
    def inactiva(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        conn.execute(
            text(
                "UPDATE Catalogo.Denominacion SET Estado = 'I' WHERE IdDenominacion = :id"
            ),
            {"id": deposito["IdDenominacion"]},
        )
        assert codigo_sql(
            conn,
            lambda: registrar(
                conn, deposito["IdTransaccion"], deposito["IdDenominacion"], ["LAB0001"]
            ),
        ) == (51206, "DENOMINACION_NO_VALIDA")

    def moneda(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        id_moneda = conn.scalar(
            text("""
            INSERT Catalogo.Denominacion (TipoPieza, Valor, Descripcion, Estado)
            OUTPUT inserted.IdDenominacion
            VALUES ('Moneda', :valor, 'Moneda ficticia E703', 'A')
            """),
            {"valor": deposito["Valor"]},
        )
        assert codigo_sql(
            conn,
            lambda: registrar(conn, deposito["IdTransaccion"], int(id_moneda), ["X1"]),
        ) == (51206, "DENOMINACION_NO_VALIDA")
        # El servicio tampoco pide series de la moneda del mismo valor.
        assert (
            service._denominaciones_con_serie(
                conn,
                [Desglose(id_denominacion=int(id_moneda), cantidad=1)],
                deposito["Fecha"],
                deposito["IdAgencia"].strip(),
            )
            is None
        )

    en_transaccion(inactiva)
    en_transaccion(moneda)


def test_series_no_superan_los_billetes_del_desglose(deposito: dict[str, Any]) -> None:
    def escenario(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}"]')
        cantidad = int(deposito["Cantidad"])
        series = [f"LAB{n:05d}" for n in range(cantidad)]
        registrar(
            conn, deposito["IdTransaccion"], deposito["IdDenominacion"], series[:-1]
        )
        assert codigo_sql(
            conn,
            lambda: registrar(
                conn,
                deposito["IdTransaccion"],
                deposito["IdDenominacion"],
                ["EXTRA1", "EXTRA2"],
            ),
        ) == (51214, "SERIES_SUPERAN_DESGLOSE")

    en_transaccion(escenario)


def test_validaciones_previas_se_conservan(deposito: dict[str, Any]) -> None:
    casos: list[tuple[str, int]] = [
        ("[]", 51209),
        ('["A1","a1"]', 51208),
        ('[""]', 51207),
    ]
    for series, numero in casos:

        def escenario(
            conn: Connection, series: str = series, numero: int = numero
        ) -> None:
            politica(conn, f'["{facial(deposito["Valor"])}"]')
            with pytest.raises(DBAPIError, match=str(numero)):
                conn.execute(
                    text("""
                    EXEC Boveda.usp_RegistrarSeriesBilletes @IdTransaccion = :tx,
                         @IdDenominacion = :den, @CantidadDeclarada = 1, @SeriesJson = :json
                    """),
                    {
                        "tx": deposito["IdTransaccion"],
                        "den": deposito["IdDenominacion"],
                        "json": series,
                    },
                )

        en_transaccion(escenario)


# --- E0-09 y servicio --------------------------------------------------------------------


def test_e009_valida_la_lista_contra_el_catalogo(deposito: dict[str, Any]) -> None:
    def escenario(conn: Connection) -> None:
        clave = "CAJ_SERIES_DENOMINACIONES"
        desde = date(2099, 1, 1)
        general.validar(
            conn, clave, f'["{facial(deposito["Valor"])}"]', desde, None, None
        )
        for invalido, esperado in (
            ('["7.00"]', "DENOMINACION_NO_VALIDA"),
            ('["10","10.00"]', "TIPO_PARAMETRO_INVALIDO"),
            ('["cien"]', "TIPO_PARAMETRO_INVALIDO"),
        ):
            with pytest.raises(HTTPException) as error:
                general.validar(conn, clave, invalido, desde, None, None)
            assert cast(dict[str, str], error.value.detail)["code"] == esperado

    en_transaccion(escenario, migrar=False)


def test_servicio_falla_cerrado_si_la_lista_no_es_de_billetes_activos(
    deposito: dict[str, Any],
) -> None:
    def escenario(conn: Connection) -> None:
        politica(conn, f'["{facial(deposito["Valor"])}","7.00"]')
        with pytest.raises(HTTPException) as error:
            service._denominaciones_con_serie(
                conn,
                [Desglose(id_denominacion=deposito["IdDenominacion"], cantidad=1)],
                deposito["Fecha"],
                deposito["IdAgencia"].strip(),
            )
        assert error.value.status_code == 503

    en_transaccion(escenario, migrar=False)


# --- Scripts para SSMS ----------------------------------------------------------------------


DEPOSITO = "e7/configurar_azure_e703_deposito.sql"
RETIRO = "e7/configurar_azure_e704_retiro.sql"


def script_deposito(conn: Connection, **decisiones: str) -> str:
    return script(conn, DEPOSITO, **decisiones)


def script(conn: Connection, archivo: str, **decisiones: str) -> str:
    """Un script de configuración con las decisiones dadas, apuntando a la base local."""
    sql = (SCRIPTS / archivo).read_text(encoding="utf-8")
    base = conn.scalar(text("SELECT DB_NAME()"))
    sql = sql.replace("IF DB_NAME() <> N'CooperativaDB'", f"IF DB_NAME() <> N'{base}'")
    for nombre, valor in decisiones.items():
        sql, cambios = re.subn(
            rf"(DECLARE @{nombre} [^=]+= )[^;]+;", rf"\g<1>{valor};", sql, count=1
        )
        assert cambios == 1, nombre
    return sql


def valores(conn: Connection, clave: str) -> list[tuple[Any, ...]]:
    return [
        tuple(f)
        for f in conn.execute(
            text("""
            SELECT v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta, v.IdValorAnterior
            FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
            WHERE p.Clave = :clave AND v.Estado = 'A' ORDER BY v.IdParametroValor
            """),
            {"clave": clave},
        )
    ]


def sin_comisiones_de_deposito(conn: Connection, tipo: str = "Deposito") -> None:
    """Aísla la dependencia con E7-05: ninguna comisión vigente para la operación en VENT."""
    conn.execute(
        text("""
        UPDATE a SET VigenciaDesde = '19990101', VigenciaHasta = '20000101'
        FROM Transacciones.ComisionTipoTransaccion a
        JOIN Canal.Canal c ON c.IdCanal = a.IdCanal AND c.CodigoCanal = 'VENT'
        WHERE a.CodigoTipoTransaccion = :tipo
        """),
        {"tipo": tipo},
    )


BASICAS = {
    "Confirmar": "1",
    "Responsable": f"'{ACTOR}'",
    "VigenciaDesde": "'20990101'",
    "MontoOrigenFondos": "9876.50",
    "HabilitarDeposito": "1",
}


def test_script_deposito_configura_solo_el_deposito(deposito: dict[str, Any]) -> None:
    def escenario(conn: Connection) -> None:
        sin_comisiones_de_deposito(conn)
        retiro_antes = valores(conn, "FUNCION_CAJA_RETIRO")
        series = f"N'[\"{facial(deposito['Valor'])}\"]'"
        sql = script_deposito(
            conn, **BASICAS, SeriesDenominaciones=series, ConfirmarImpactoE909="1"
        )
        conn.exec_driver_sql(sql)
        umbral = valores(conn, "CAJ_MONTO_ORIGEN_FONDOS")
        assert umbral[-1][:3] == (None, "9876.50", date(2099, 1, 1))
        assert umbral[-1][4] is not None  # enlaza el valor anterior, como E0-09
        assert valores(conn, "FUNCION_CAJA_DEPOSITO")[-1][1] == "true"
        assert (
            valores(conn, "CAJ_SERIES_DENOMINACIONES")[-1][1]
            == f'["{facial(deposito["Valor"])}"]'
        )
        assert valores(conn, "FUNCION_CAJA_RETIRO") == retiro_antes
        # Reejecutar no duplica.
        totales = [
            len(valores(conn, c))
            for c in ("CAJ_MONTO_ORIGEN_FONDOS", "FUNCION_CAJA_DEPOSITO")
        ]
        conn.exec_driver_sql(sql)
        assert totales == [
            len(valores(conn, c))
            for c in ("CAJ_MONTO_ORIGEN_FONDOS", "FUNCION_CAJA_DEPOSITO")
        ]
        # E0-09 lee el valor nuevo desde su fecha.
        assert (
            general.valor(conn, "CAJ_MONTO_ORIGEN_FONDOS", date(2099, 1, 2)) == 9876.5
        )

    en_transaccion(escenario)


@pytest.mark.parametrize(
    ("extra", "numero"),
    [
        ({"Confirmar": "0"}, 57790),
        ({"Responsable": "'Juan Perez'"}, 57806),
        ({"MontoOrigenFondos": "NULL"}, 57792),
        ({"AgenciaDeposito": "'ZZZ'"}, 57795),
        ({"SeriesDenominaciones": "N'[\"7.00\"]'", "ConfirmarImpactoE909": "1"}, 57789),
        (
            {
                "SeriesDenominaciones": 'N\'["PROPIO","PROPIO"]\'',
                "ConfirmarImpactoE909": "1",
            },
            57789,
        ),
        ({"SeriesDenominaciones": "N'[\"PROPIO\"]'"}, 57804),
    ],
)
def test_script_deposito_se_detiene_sin_cambiar_nada(
    deposito: dict[str, Any], extra: dict[str, str], numero: int
) -> None:
    def escenario(conn: Connection) -> None:
        sin_comisiones_de_deposito(conn)
        antes = valores(conn, "CAJ_MONTO_ORIGEN_FONDOS")
        decisiones = {
            k: v.replace("PROPIO", facial(deposito["Valor"]))
            for k, v in {**BASICAS, **extra}.items()
        }
        with pytest.raises(DBAPIError, match=str(numero)):
            conn.exec_driver_sql(script_deposito(conn, **decisiones))
        assert valores(conn, "CAJ_MONTO_ORIGEN_FONDOS") == antes

    en_transaccion(escenario)


@pytest.mark.parametrize(
    ("archivo", "tipo", "decisiones"),
    [
        (DEPOSITO, "Deposito", BASICAS),
        (
            RETIRO,
            "Retiro",
            {
                "Confirmar": "1",
                "Responsable": f"'{ACTOR}'",
                "VigenciaDesde": "'20990101'",
                "HabilitarRetiro": "1",
            },
        ),
    ],
)
def test_script_exige_cobro_sis_solo_con_comisiones(
    archivo: str, tipo: str, decisiones: dict[str, str]
) -> None:
    """Dependencia real con E7-05: comisión vigente para la operación y sin cobro por SIS."""

    def escenario(conn: Connection) -> None:
        sin_comisiones_de_deposito(conn, tipo)
        conn.execute(
            text("""
            UPDATE t SET Permitido = 0 FROM Transacciones.TipoTransaccionCanal t
            JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS'
            WHERE t.CodigoTipo = 'Cobro_Comision'
            """)
        )
        # Sin comisiones, la operación se configura sin el código de SIS.
        conn.exec_driver_sql(script(conn, archivo, **decisiones))
        # Comisión ficticia fija de 1,00 para la operación en VENT, vigente desde 2020.
        id_comision = conn.scalar(
            text("""
            SET NOCOUNT ON;
            DECLARE @id TABLE (IdComision int);
            INSERT Transacciones.Comisiones (CodigoComision, TipoComision, TipoCalculo, Valor,
                IdCanal, Descripcion, VigenciaDesde, Estado, Categoria)
            OUTPUT inserted.IdComision INTO @id
            SELECT 'E703T', 'Otro', 'Fijo', 1.00, c.IdCanal, 'Comisión ficticia E703',
                   '20200101', 'A', (SELECT TOP (1) Codigo FROM Transacciones.CategoriaServicio)
            FROM Canal.Canal c WHERE c.CodigoCanal = 'VENT';
            SELECT IdComision FROM @id;
            """)
        )
        conn.execute(
            text("""
            INSERT Transacciones.ComisionValor (IdComision, Valor, VigenciaDesde)
            VALUES (:id, 1.00, '20200101');
            INSERT Transacciones.ComisionTipoTransaccion
                (CodigoTipoTransaccion, IdCanal, IdComision, VigenciaDesde, Estado, RegistradoPor)
            SELECT :tipo, IdCanal, :id, '20200101', 'A',
                   COALESCE((SELECT TOP (1) RegistradoPor FROM Transacciones.ComisionTipoTransaccion), 1)
            FROM Canal.Canal WHERE CodigoCanal = 'VENT';
            """),
            {"id": id_comision, "tipo": tipo},
        )
        with pytest.raises(DBAPIError, match="57802"):
            conn.exec_driver_sql(
                script(conn, archivo, **{**decisiones, "VigenciaDesde": "'20990201'"})
            )
        # Con el cobro por SIS permitido, la misma configuración procede.
        conn.execute(
            text("""
            UPDATE t SET Permitido = 1 FROM Transacciones.TipoTransaccionCanal t
            JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS'
            WHERE t.CodigoTipo = 'Cobro_Comision'
            """)
        )
        conn.exec_driver_sql(
            script(conn, archivo, **{**decisiones, "VigenciaDesde": "'20990201'"})
        )

    en_transaccion(escenario)


def test_script_combinado_ya_no_configura_nada() -> None:
    def escenario(conn: Connection) -> None:
        with pytest.raises(DBAPIError, match="57788"):
            conn.exec_driver_sql(
                (SCRIPTS / "e7/configurar_azure_e7.sql").read_text(encoding="utf-8")
            )

    en_transaccion(escenario, migrar=False)


def test_verificador_es_de_solo_lectura_y_completo() -> None:
    sql = (SCRIPTS / "verificacion/e703_bloqueos_ventanilla.sql").read_text(
        encoding="utf-8"
    )
    sin_comentarios = re.sub(r"--[^\n]*|/\*.*?\*/", "", sql, flags=re.DOTALL).upper()
    escrituras = "INSERT UPDATE DELETE MERGE EXEC CREATE ALTER DROP TRUNCATE INTO GRANT"
    for palabra in escrituras.split():
        assert not re.search(rf"\b{palabra}\b", sin_comentarios), palabra

    def escenario(conn: Connection) -> int:
        cursor = cast(Any, conn.connection).cursor()
        cursor.execute(sql)
        conjuntos = 0
        while True:
            if cursor.description is not None:
                cursor.fetchall()
                conjuntos += 1
            if not cursor.nextset():
                break
        return conjuntos

    assert en_transaccion(escenario) >= 20
