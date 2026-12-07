import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
MIGRATION = (
    BACKEND
    / "migrations"
    / "cooperativa"
    / "202612071000_e908_historico_vinculos.up.sql"
)
DIAGNOSTICO = (
    BACKEND / "scripts" / "sql" / "e908" / "diagnosticar_historico_vinculos.sql"
)
PREDIAGNOSTICO = (
    BACKEND / "scripts" / "sql" / "e908" / "diagnosticar_auxiliares_historicos_pre.sql"
)
CONCILIACION = (
    BACKEND / "scripts" / "sql" / "e908" / "conciliar_auxiliares_historicos.sql"
)


def _sin_comentarios(sql: str) -> str:
    return re.sub(r"--[^\r\n]*|/\*.*?\*/", " ", sql, flags=re.DOTALL).upper()


def test_migracion_vincula_desembolso_y_cuotas_por_solicitud_idempotentemente() -> None:
    sql = re.sub(
        r"\s+", " ", _sin_comentarios(MIGRATION.read_text(encoding="utf-8-sig"))
    )

    assert (
        "SET IDCREDITO=C.IDCREDITO FROM CREDITO.CREDITODESEMBOLSO D JOIN CREDITO.CREDITO C ON C.IDSOLICITUD=D.IDSOLICITUD"
        in sql
    )
    assert (
        "SET IDCREDITO=C.IDCREDITO FROM CREDITO.CREDITOCUOTA Q JOIN CREDITO.CREDITO C ON C.IDSOLICITUD=Q.IDSOLICITUD"
        in sql
    )
    assert "D.ESTADO='DESEMBOLSADO' AND D.IDCREDITO IS NULL" in sql
    assert "Q.IDCREDITO IS NULL" in sql
    assert "SET XACT_ABORT ON" in sql
    assert (
        "BEGIN TRANSACTION" in sql
        and "COMMIT TRANSACTION" in sql
        and "ROLLBACK TRANSACTION" in sql
    )
    assert "SESSION_CONTEXT(N'MIGRATION_DATABASE')" in sql


def test_migracion_aborta_ante_referencias_ambiguas_o_cruzadas() -> None:
    sql = _sin_comentarios(MIGRATION.read_text(encoding="utf-8-sig"))

    assert "D.IDCREDITO<>C.IDCREDITO" in sql
    assert "D.IDCREDITO IS NULL OR D.IDCREDITO<>C.IDCREDITO" in sql
    assert "HAVING COUNT_BIG(*)<>1" in sql
    assert "Q.IDCREDITO<>C.IDCREDITO" in sql
    assert "HAVING COUNT_BIG(*)>1" in sql
    assert (
        "THROW 57724" in sql
        and "THROW 57726" in sql
        and "THROW 57728" in sql
        and "THROW 57731" in sql
    )


def test_diagnostico_es_solo_lectura_y_detecta_vinculos_de_ambas_tablas() -> None:
    sql = _sin_comentarios(DIAGNOSTICO.read_text(encoding="utf-8-sig"))

    assert "FROM CREDITO.CREDITODESEMBOLSO D" in sql
    assert "D.ESTADO IN ('DESEMBOLSADO','REVERSADO')" in sql
    assert "LEFT JOIN CREDITO.CREDITO C ON C.IDSOLICITUD=D.IDSOLICITUD" in sql
    assert "LEFT JOIN CREDITO.CREDITO C_BY_ID ON C_BY_ID.IDCREDITO=D.IDCREDITO" in sql
    assert "LEFT JOIN CREDITO.CREDITO C ON C.IDSOLICITUD=Q.IDSOLICITUD" in sql
    assert "D.ESTADO='DESEMBOLSADO'" in sql
    assert "D.IDTRANSACCIONDESEMBOLSO IS NULL THEN CONVERT(BIGINT,0)" in sql
    assert "FROM CREDITO.CREDITO C" in sql
    assert not re.search(
        r"\b(INSERT|UPDATE|DELETE|MERGE|ALTER|CREATE|DROP|TRUNCATE)\s+(INTO\s+)?[\w\[]",
        sql,
    )


def test_prediagnostico_funciona_sin_esquema_e9_y_es_solo_lectura() -> None:
    sql = _sin_comentarios(PREDIAGNOSTICO.read_text(encoding="utf-8-sig"))

    assert "FROM CREDITO.CREDITODESEMBOLSO D" in sql
    assert "FROM CREDITO.CREDITODESEMBOLSO D" in sql
    assert "CONTABILIDAD.MOVIMIENTOSCONTABLES" in sql
    assert "REVERSADOREQUIERECONCILIACIONCOMPLETA" in sql
    assert "IDTRANSACCIONDESEMBOLSO" in sql
    assert "FROM CREDITO.CREDITO C" not in sql
    assert not re.search(
        r"\b(INSERT|UPDATE|DELETE|MERGE|ALTER|CREATE|DROP|TRUNCATE)\s+(INTO\s+)?[\w\[]",
        sql,
    )


def test_conciliacion_incluye_creditos_reconstruidos_y_no_filtra_vinculos_nulos() -> (
    None
):
    sql = _sin_comentarios(CONCILIACION.read_text(encoding="utf-8-sig"))
    compacto = re.sub(r"\s+", " ", sql)

    assert "LEFT JOIN CREDITO.CREDITO C ON C.IDCREDITO=D.IDCREDITO" in compacto
    assert "LEFT JOIN CREDITO.CREDITO CS ON CS.IDSOLICITUD=D.IDSOLICITUD" in compacto
    assert "FROM CREDITO.CREDITO C WHERE NOT EXISTS" in compacto
    assert "D.ESTADO IN ('DESEMBOLSADO','REVERSADO')" in compacto
    assert not re.search(
        r"WHERE\s+D\.ESTADO\s*=\s*'DESEMBOLSADO'\s+AND\s+D\.IDCREDITO\s+IS\s+NULL",
        compacto,
    )
    assert "MONTODESEMBOLSADO" in compacto
    assert "ASIENTONOLOCALIZADO" in compacto
    assert "ASIENTOSDESCUADRADOS" in compacto
    assert "PRINCIPALMAYORNO CUADRA".replace(" ", "") in compacto
    assert (
        "CODIGOCUENTA LIKE '1402%'" in compacto
        and "CODIGOCUENTA LIKE '1404%'" in compacto
    )
    assert "A.IDASIENTOREVERSION=O.IDASIENTOCONTABLE" in compacto
    assert "RESULTADOVINCULOCUOTA" in compacto
    assert "CUOTA_IDCREDITO_INEXISTENTE" in compacto


def test_paquete_ssms_contiene_el_bloque_individual_sin_divergencias() -> None:
    package = BACKEND / "docs" / "e9-paquete-migraciones-ssms.md"
    text = package.read_text(encoding="utf-8-sig")
    section = text.split("### 13. CooperativaDB", maxsplit=1)[1]
    embedded = section.split("```sql\n", maxsplit=1)[1].split("\n```", maxsplit=1)[0]

    assert embedded.strip() == MIGRATION.read_text(encoding="utf-8-sig").strip()


def test_diagnostico_contable_es_solo_lectura() -> None:
    sql = _sin_comentarios(CONCILIACION.read_text(encoding="utf-8-sig"))
    assert not re.search(
        r"\b(INSERT|UPDATE|DELETE|MERGE|ALTER|CREATE|DROP|TRUNCATE)\s+(INTO\s+)?[\w\[]",
        sql,
    )
