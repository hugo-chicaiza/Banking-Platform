"""Comprobación de solo lectura de la multientidad, repetible.

Desde Backend: python -m scripts.verificar_multientidad [--claves]
Las bases se configuran mediante Settings. Sale con código 1 si alguna tabla no tiene
grupo (propiedad extendida `multientidad`) o una propia no tiene
`IdEntidad smallint NOT NULL` con su DEFAULT `DF_<Tabla>_IdEntidad`. Con `--claves`
(fase 3) también si una clave única o una FK entre tablas propias no lleva IdEntidad.
"""

import sys
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text

from app.core.database.db import get_engine

GRUPOS = {"Propia", "Común", "Técnica", "Decidir", "Registro de entidades"}
# La crea el ejecutor de migraciones, no una migración: no lleva grupo
EXENTAS = {("Migracion", "Bitacora")}

_TABLAS = text("""
    SELECT s.name AS esquema, t.name AS tabla,
           CONVERT(nvarchar(40), p.value) AS grupo,
           TYPE_NAME(c.system_type_id) AS tipo, c.is_nullable AS anulable,
           d.name AS defecto
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0
       AND p.name = N'multientidad'
    LEFT JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id
    WHERE t.is_ms_shipped = 0
    ORDER BY s.name, t.name
""")


def revisar(filas: Iterable[Mapping[Any, Any]]) -> list[str]:
    fallos = []
    for f in filas:
        if (f["esquema"], f["tabla"]) in EXENTAS:
            continue
        nombre = f"{f['esquema']}.{f['tabla']}"
        if f["grupo"] not in GRUPOS:
            fallos.append(f"{nombre}: sin grupo multientidad válido")
        elif f["grupo"] == "Propia":
            if f["tipo"] != "smallint" or f["anulable"]:
                fallos.append(f"{nombre}: falta IdEntidad smallint NOT NULL")
            elif f["defecto"] != f"DF_{f['tabla']}_IdEntidad":
                fallos.append(f"{nombre}: falta DF_{f['tabla']}_IdEntidad")
    return fallos


def main(argv: list[str] | None = None) -> int:
    claves = "--claves" in (sys.argv[1:] if argv is None else argv)
    # Importación tardía: el generador importa los grupos de este módulo
    from scripts.multientidad_fase3 import leer, revisar_claves

    total = 0
    for base in ("cooperativa", "seguridad"):
        with get_engine(base).connect() as conn:
            filas = conn.execute(_TABLAS).mappings().all()
            otros, avisos = revisar_claves(leer(conn, base)) if claves else ([], [])
        fallos = revisar(filas)
        # "sin grupo" ya lo informa revisar
        fallos += [f for f in otros if "sin grupo" not in f]
        if not filas:
            fallos = ["no se ve ninguna tabla"]
        print(f"{base}: {len(filas)} tablas, {len(fallos)} fallos")
        for fallo in fallos:
            print(f"  {fallo}")
        for aviso in avisos:
            print(f"  aviso: {aviso}")
        total += len(fallos)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
