"""Migraciones de E4-04 (#383): asientos manuales.

Sin base de datos: se revisa el texto de los guiones (guarda de base destino, objetos
idempotentes y reversión que conserva el histórico). La ejecución real se prueba en la
base de desarrollo.
"""

import re
from pathlib import Path

from app.core.migraciones.archivos import NOMBRE, lotes

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_COOPERATIVA = (
    _MIGRACIONES / "cooperativa" / "202611302005_contabilidad_asientos_manuales"
)
_SEGURIDAD = _MIGRACIONES / "seguridad" / "202611302010_contabilidad_asientos_manuales"
_OPERACIONES = ("CON-ASIENTO-MANUAL", "CON-ASIENTO-REVERSO")
_EVENTOS = (
    "CON_ASIENTO_MANUAL_ANULADO",
    "CON_ASIENTO_MANUAL_CREADO",
    "CON_ASIENTO_MANUAL_EDITADO",
)


def _leer(base: Path, sufijo: str) -> str:
    return base.with_name(base.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


_TABLA_VARIABLE = re.compile(
    r"DECLARE\s+@\w+\s+table\s*\((.*?)\);", re.IGNORECASE | re.DOTALL
)
_TEXTO = re.compile(r"^\w+\s+n?(?:var)?char\b", re.IGNORECASE)


def _columnas_de_texto(sql: str) -> list[str]:
    """Columnas char/varchar/nchar/nvarchar de las tablas variables del guion."""
    columnas = []
    for cuerpo in _TABLA_VARIABLE.findall(sql):
        for columna in cuerpo.split(","):
            columna = " ".join(columna.split())
            if _TEXTO.match(columna):
                columnas.append(columna)
    return columnas


# ---------------------------------------------------------------------------
# Cooperativa: tipo manual, líneas del borrador, anulación y secuencia
# ---------------------------------------------------------------------------


def test_cooperativa_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_COOPERATIVA.name + ".up.sql")
    assert _COOPERATIVA.with_name(_COOPERATIVA.name + ".down.sql").exists()


def test_cooperativa_exige_la_base_destino_y_una_sola_transaccion():
    for sufijo in (".up.sql", ".down.sql"):
        sql = _leer(_COOPERATIVA, sufijo)
        guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
        assert guarda < sql.index("BEGIN TRANSACTION")
        assert "SET XACT_ABORT ON" in sql
        assert sql.rstrip().endswith("COMMIT TRANSACTION;")
        assert len(lotes(sql)) == 1  # sin GO: todo o nada


def test_cooperativa_crea_objetos_solo_si_faltan():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert (
        "IF OBJECT_ID(N'Contabilidad.SeqBorradorAsiento', N'SO') IS NULL "
        "CREATE SEQUENCE Contabilidad.SeqBorradorAsiento AS bigint" in sql
    )
    for tabla in ("AsientoManualLinea", "AsientoManualAnulacion"):
        assert (
            f"IF OBJECT_ID(N'Contabilidad.{tabla}', N'U') IS NULL "
            f"CREATE TABLE Contabilidad.{tabla}" in sql
        )
    assert (
        "IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK, HOLDLOCK) "
        "WHERE Codigo = 'ASIENTO_MANUAL')" in sql
    )


def test_cooperativa_tipo_manual_no_se_sobrescribe():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert "VALUES ('ASIENTO_MANUAL', N'Asiento manual'" in sql
    assert ", 1, 'A');" in sql  # EsManual = 1, activo
    # Si ya existía con EsManual = 0, la migración se detiene en vez de cambiarlo
    assert "WHERE Codigo = 'ASIENTO_MANUAL' AND EsManual = 1) THROW 57840" in sql


def test_cooperativa_reglas_de_las_lineas():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert "REFERENCES Contabilidad.AsientoContable (IdAsientoContable)" in sql
    assert "REFERENCES Contabilidad.CuentasContables (IdCuentaContable)" in sql
    assert "CHECK (TipoMovimiento IN ('DEBITO', 'CREDITO'))" in sql
    assert "Monto decimal(18, 2) NOT NULL" in sql
    assert "CHECK (Monto > 0)" in sql
    assert "UNIQUE (IdAsientoContable, Orden)" in sql
    # Sin CHECK de cuadre: el borrador puede guardarse sin cuadrar
    assert "SUM(" not in sql


def test_cooperativa_numero_provisional_cabe_en_la_columna():
    # 'B' + bigint (19 dígitos como máximo) = 20 = AsientoContable.NumeroAsiento
    assert len("B" + str(2**63 - 1)) == 20
    assert "AS bigint" in _leer(_COOPERATIVA, ".up.sql")


def test_cooperativa_down_conserva_el_historico():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".down.sql"))

    linea = sql.index("FROM Contabilidad.AsientoManualLinea WITH (UPDLOCK, HOLDLOCK)")
    anulacion = sql.index(
        "FROM Contabilidad.AsientoManualAnulacion WITH (UPDLOCK, HOLDLOCK)"
    )
    asientos = sql.index("WHERE IdTipoAsiento = @tipo")
    borrado = sql.index("DROP TABLE IF EXISTS Contabilidad.AsientoManualAnulacion")
    assert max(linea, anulacion, asientos) < borrado
    assert "DROP SEQUENCE IF EXISTS Contabilidad.SeqBorradorAsiento" in sql
    # Solo borra el tipo que creó (propiedad extendida), no uno que ya existía
    assert "name = N'E404_TipoAsientoManual'" in sql
    assert "WHERE IdTipoAsiento = @tipo AND Codigo = 'ASIENTO_MANUAL'" in sql


# ---------------------------------------------------------------------------
# Seguridad: operaciones de aprobación, permiso y eventos
# ---------------------------------------------------------------------------


def test_seguridad_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_SEGURIDAD.name + ".up.sql")
    assert _SEGURIDAD.with_name(_SEGURIDAD.name + ".down.sql").exists()


def test_seguridad_exige_la_base_destino_y_una_sola_transaccion():
    for sufijo in (".up.sql", ".down.sql"):
        sql = _leer(_SEGURIDAD, sufijo)
        guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
        assert guarda < sql.index("BEGIN TRANSACTION")
        assert "SET XACT_ABORT ON" in sql
        assert sql.rstrip().endswith("COMMIT TRANSACTION;")
        assert len(lotes(sql)) == 1


def test_seguridad_registra_las_dos_operaciones_con_los_roles_de_escritura():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".up.sql"))

    for codigo in _OPERACIONES:
        assert f"('{codigo}', N'" in sql
    assert "'Contabilidad', 'cooperativa'" in sql
    assert (
        """N'["ADMIN","CONTADOR","SUPERVISOR"]', 'con-plantilla-aprobar', 1, 'A'"""
        in sql
    )
    # Idempotente y sin sobrescribir una definición distinta
    assert "WHERE NOT EXISTS ( SELECT 1 FROM Seguridad.TransaccionesInterfaz" in sql
    assert "existe con otra definicion" in sql


def test_seguridad_siembra_los_eventos_del_borrador_en_transaccion():
    sql = _leer(_SEGURIDAD, ".up.sql")

    for codigo in _EVENTOS:
        assert f"('{codigo}', 'contabilidad', 'Sensible', 1)" in sql


def test_seguridad_tablas_variables_con_la_intercalacion_de_las_columnas_reales():
    # Error 468 en dev: una tabla variable toma la intercalación de la base y
    # TransaccionesInterfaz.CodigoTransaccion es Latin1_General_100_BIN2
    # (seguridad/202611180800). Cada columna de texto declara la de su columna real.
    columnas = _columnas_de_texto(_leer(_SEGURIDAD, ".up.sql"))

    assert columnas == [
        "CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY",
        "NombreTransaccion nvarchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS",
        "CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY",
        "Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS",
        "Severidad varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS",
    ]
    assert all(" COLLATE " in c for c in columnas)


def test_cooperativa_sin_tablas_variables_de_texto():
    assert _columnas_de_texto(_leer(_COOPERATIVA, ".up.sql")) == []


def test_seguridad_down_conserva_el_historial():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".down.sql"))

    solicitudes = sql.index(
        "FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)"
    )
    bitacora = sql.index("FROM Auditoria.vw_Bitacora")
    borrado = sql.index("DELETE FROM Seguridad.TransaccionesInterfaz")
    assert max(solicitudes, bitacora) < borrado
    for codigo in (*_OPERACIONES, *_EVENTOS):
        assert f"'{codigo}'" in sql


def test_permiso_de_aprobacion_para_los_tres_roles():
    from app.core.security.permisos import PERMISOS, permisos_de

    assert PERMISOS["con-plantilla-aprobar"] == ("CONTADOR", "ADMIN", "SUPERVISOR")
    for rol in ("CONTADOR", "ADMIN", "SUPERVISOR"):
        assert "con-plantilla-aprobar" in permisos_de((rol,))
    for rol in ("AUDITOR", "CAJERO", "ASESOR", "APROBADOR_CREDITO"):
        assert "con-plantilla-aprobar" not in permisos_de((rol,))


def test_reutiliza_el_permiso_de_aprobacion_contable_existente():
    # Sin permiso nuevo en WorkOS: el mismo de CON-PLANTILLA y CON-MAPEO
    from app.core.security.permisos import PERMISOS
    from app.modules.contabilidad import asientos_manuales, cuentas_producto, plantillas

    assert "con-asiento-aprobar" not in PERMISOS
    assert asientos_manuales.PERMISO_APROBACION == "con-plantilla-aprobar"
    assert "con-plantilla-aprobar" in Path(plantillas.__file__).read_text(
        encoding="utf-8"
    )
    assert "con-plantilla-aprobar" in Path(cuentas_producto.__file__).read_text(
        encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Seguridad: eventos del envío, la contabilización y el reverso
# ---------------------------------------------------------------------------

_EVENTOS_EJECUCION = (
    _MIGRACIONES / "seguridad" / "202611302020_contabilidad_asientos_manuales_eventos"
)


def test_eventos_de_ejecucion_con_su_modo_de_transaccion():
    sql = _leer(_EVENTOS_EJECUCION, ".up.sql")

    assert NOMBRE.fullmatch(_EVENTOS_EJECUCION.name + ".up.sql")
    assert len(lotes(sql)) == 1
    # Envío y solicitud de reverso: auditoría al terminar
    assert "('CON_ASIENTO_MANUAL_ENVIADO', 'contabilidad', 'Sensible', 0)" in sql
    assert "('CON_ASIENTO_REVERSO_SOLICITADO', 'contabilidad', 'Sensible', 0)" in sql
    # Contabilización y reverso: los escribe E0-08 en la transacción que aplica
    assert "('CON_ASIENTO_MANUAL_CONTABILIZADO', 'contabilidad', 'Sensible', 1)" in sql
    assert "('CON_ASIENTO_MANUAL_REVERSADO', 'contabilidad', 'Sensible', 1)" in sql


def test_eventos_de_ejecucion_down_conserva_la_bitacora():
    sql = _sin_espacios(_leer(_EVENTOS_EJECUCION, ".down.sql"))

    assert sql.index("FROM Auditoria.vw_Bitacora") < sql.index("DELETE t FROM")
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
