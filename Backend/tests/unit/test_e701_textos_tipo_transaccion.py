"""E7-01: el mapeo de 202612091900_e7401_textos_tipo_transaccion es el del diagnóstico.

Comprobación estática (sin base de datos): up y down comparten el mismo mapeo, el texto
anterior es exactamente el de Azure y la migración solo escribe en TipoTransaccion.
"""

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
BASE = RAIZ / "migrations/cooperativa/202612091900_e7401_textos_tipo_transaccion"
HEX_AZURE = (
    "41637265646974616369F36E2064656C206372E96469746F20656E206C61206375656E74612064656C"
    "20736F63696F"
)
NUEVO = "Acreditación del crédito en la cuenta del cliente"
MAPEO = re.compile(
    r"\('(?P<tipo>\w+)', N'(?P<columna>\w+)', 0x(?P<anterior>[0-9A-F]+),\s*"
    r"N'(?P<nuevo>[^']*)',\s*0x(?P<bytes>[0-9A-F]+)\)"
)


def leer(sentido: str) -> str:
    return Path(f"{BASE}.{sentido}.sql").read_text(encoding="utf-8")


def sin_comentarios(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", "", sql)


def test_mapeo_exacto_del_diagnostico_de_azure() -> None:
    for sentido in ("up", "down"):
        filas = MAPEO.findall(leer(sentido))
        assert filas == [
            (
                "Desembolso_Credito",
                "Descripcion",
                HEX_AZURE,
                NUEVO,
                NUEVO.encode("cp1252").hex().upper(),
            )
        ]
    anterior = bytes.fromhex(HEX_AZURE).decode("cp1252")
    assert anterior == "Acreditación del crédito en la cuenta del socio"


def test_solo_escribe_en_tipo_transaccion() -> None:
    for sentido in ("up", "down"):
        sql = sin_comentarios(leer(sentido))
        destinos = set(re.findall(r"^UPDATE (\w+) SET", sql, re.MULTILINE))
        assert destinos == {"t"}
        assert sql.count("FROM Transacciones.TipoTransaccion t\n") == 2
        assert not re.search(r"\b(INSERT|DELETE|UPDATE)\s+(Transacciones|Canal)\.", sql)
        assert "TipoTransaccionCanal" not in sql
        assert "CodigoTipo =" not in sql.split("UPDATE t SET")[1].split("FROM")[0]


def test_protecciones_presentes() -> None:
    up, down = leer("up"), leer("down")
    for codigo in ("57476", "57477", "57478", "57479"):
        assert f"THROW {codigo}" in up
    for codigo in ("57476", "57477", "57478", "57479"):
        assert f"THROW {codigo}" in down
    for sql in (up, down):
        assert "SET XACT_ABORT ON;" in sql
        assert "SESSION_CONTEXT(N'migration_database')" in sql
