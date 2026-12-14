"""Reaplicación y reversión del paquete SSMS sobre copias SQL locales vacías de E7."""

import hashlib
import json
import os
from contextlib import closing
from pathlib import Path

import pyodbc
import pytest
from sqlalchemy import text

from tests.copias_sql import conexion_migracion, ejecutar_lote, motor
from tests.integration.test_e7_interbancarias_infra_sql_local import _bases, _migrar

BACKEND = Path(__file__).resolve().parents[2]
PAQUETE = BACKEND / "scripts/sql/e7/interbancarias_ssms"


def test_manifest_y_orden_ssms_son_reproducibles():
    manifest = json.loads((PAQUETE / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest) == 11
    assert [m["id"] for m in manifest] == sorted({m["id"] for m in manifest})
    lanzador = (PAQUETE / "aplicar.sql").read_text(encoding="utf-8")
    for m in manifest:
        for direccion in ("up", "down"):
            archivo = BACKEND / "migrations" / m["base"] / f"{m['id']}.{direccion}.sql"
            assert (
                hashlib.sha256(archivo.read_bytes()).hexdigest()
                == m[f"{direccion}_sha256"]
            )
        assert lanzador.index(f"{m['id']}.up.sql") >= 0
    assert [
        l.rsplit("\\", 1)[-1][:-1] for l in lanzador.splitlines() if l.startswith(":r")
    ] == [f"{m['id']}.up.sql" for m in manifest]


@pytest.mark.skipif(os.getenv("E7_TIB_SQL_LOCAL") != "1", reason="SQL local desechable")
def test_paquete_completo_respeta_historia_y_banderas():
    manifest = json.loads((PAQUETE / "manifest.json").read_text(encoding="utf-8"))
    with _bases() as (base_coop, base_seg):
        bases = {"cooperativa": base_coop, "seguridad": base_seg}
        coop, seg = motor(base_coop), motor(base_seg)
        try:
            with coop.connect() as c, seg.connect() as s:
                historicos = (
                    c.scalar(
                        text("SELECT COUNT_BIG(*) FROM Transacciones.Transaccion")
                    ),
                    s.scalar(
                        text("SELECT COUNT_BIG(*) FROM Seguridad.SolicitudAprobacion")
                    ),
                )
            for _ in range(2):
                for item in manifest:
                    _migrar(bases[item["base"]], f"{item['base']}/{item['id']}")
            with coop.connect() as c, seg.connect() as s:
                for motor_, script in (
                    (c, "e7_interbancarias_cooperativa.sql"),
                    (s, "e7_interbancarias_seguridad.sql"),
                ):
                    ruta = BACKEND / "scripts/sql/verificacion" / script
                    motor_.exec_driver_sql(ruta.read_text(encoding="utf-8")).close()
                assert c.execute(
                    text("""
                    SELECT v.Valor FROM Parametros.Parametro p
                    JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
                    WHERE p.Clave IN ('FUNCION_INTERBANCARIA_SALIDA','FUNCION_INTERBANCARIA_RECEPCION')
                    """)
                ).scalars().all() == ["false", "false"]
            banderas = "cooperativa/202612121520_interbancarias_banderas"
            for item in reversed(manifest):
                script = f"{item['base']}/{item['id']}"
                if script == banderas:
                    with pytest.raises(pyodbc.Error, match="58213"):
                        _migrar(base_coop, script, "down")
                    continue
                _migrar(bases[item["base"]], script, "down")
            with seg.connect() as s:
                assert (
                    s.scalar(
                        text("SELECT OBJECT_ID(N'Seguridad.InterbancariaCorrelacion')")
                    )
                    is None
                )
                assert not s.scalar(
                    text("""
                    SELECT 1 FROM Seguridad.SolicitudAprobacion
                    WHERE IdObjetivo IN ('FUNCION_INTERBANCARIA_SALIDA','FUNCION_INTERBANCARIA_RECEPCION')
                    """)
                )
            with closing(conexion_migracion(base_coop)) as c:
                c.execute(
                    "EXEC sys.sp_set_session_context N'tib_retiro_banderas', N'VERIFICADO'"
                )
                ejecutar_lote(
                    c,
                    (BACKEND / "migrations" / f"{banderas}.down.sql").read_text(
                        encoding="utf-8"
                    ),
                )
            with coop.connect() as c, seg.connect() as s:
                assert (
                    c.scalar(
                        text("SELECT OBJECT_ID(N'Transacciones.LoteInterbancario')")
                    )
                    is None
                )
                assert (
                    c.scalar(
                        text("SELECT COUNT_BIG(*) FROM Transacciones.Transaccion")
                    ),
                    s.scalar(
                        text("SELECT COUNT_BIG(*) FROM Seguridad.SolicitudAprobacion")
                    ),
                ) == historicos
        finally:
            coop.dispose()
            seg.dispose()
