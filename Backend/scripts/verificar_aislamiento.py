"""Comprobación de solo lectura de la cobertura del aislamiento (fase 4), repetible.

Desde Backend: python -m scripts.verificar_aislamiento
Sale con código 1 si una tabla no tiene grupo, si una Propia no tiene FILTER y BLOCK (todas
las operaciones) sobre IdEntidad, o si el registro de entidades está filtrado. El estado de
las políticas (activa o no) solo se informa.
"""

import re
import sys
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text

from app.core.database.db import get_engine
from scripts.generar_aislamiento import TABLAS_SQL

_PREDICADOS_SQL = text("""
    SELECT s.name AS esquema, t.name AS tabla, p.name AS politica, p.is_enabled AS activa,
           d.predicate_type_desc AS clase, d.operation_desc AS operacion,
           d.predicate_definition AS definicion
    FROM sys.security_predicates AS d
    JOIN sys.security_policies AS p ON p.object_id = d.object_id
    JOIN sys.tables AS t ON t.object_id = d.target_object_id
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
""")

_ESPERADOS = {
    "FILTER": "aislamiento.fn_filtroidentidad",
    "BLOCK": "aislamiento.fn_bloqueoidentidad",
}


def revisar(
    tablas: Iterable[Mapping[Any, Any]], predicados: Iterable[Mapping[Any, Any]]
) -> list[str]:
    puestos: dict[tuple[str, str], set[str]] = {}
    for p in predicados:
        definicion = re.sub(r"[\[\]()\s]", "", p["definicion"]).lower()
        # operación nula: el bloqueo cubre inserción, actualización y borrado
        if p["operacion"] is None and definicion == _ESPERADOS.get(p["clase"]):
            puestos.setdefault((p["esquema"], p["tabla"]), set()).add(p["clase"])
        else:
            puestos.setdefault((p["esquema"], p["tabla"]), set()).add("otro")

    fallos = []
    for f in tablas:
        clave = (f["esquema"], f["tabla"])
        nombre = ".".join(clave)
        hay = puestos.get(clave, set())
        if not f["grupo"] and clave != ("Migracion", "Bitacora"):
            fallos.append(f"{nombre}: sin grupo multientidad")
        elif f["grupo"] == "Propia":
            fallos += [f"{nombre}: falta {c}" for c in _ESPERADOS if c not in hay]
            if "otro" in hay:
                fallos.append(f"{nombre}: predicado inesperado")
        elif f["grupo"] == "Registro de entidades" and hay:
            fallos.append(f"{nombre}: el registro de entidades no se filtra")
    return fallos


def main() -> int:
    total = 0
    for base in ("cooperativa", "seguridad"):
        with get_engine(base).connect() as conn:
            tablas = conn.execute(TABLAS_SQL).mappings().all()
            predicados = conn.execute(_PREDICADOS_SQL).mappings().all()
        fallos = revisar(tablas, predicados) if tablas else ["no se ve ninguna tabla"]
        total += len(fallos)
        print(f"{base}: {len(tablas)} tablas, {len(fallos)} fallos")
        for fallo in fallos:
            print(f"  {fallo}")
        estados = {p["politica"]: p["activa"] for p in predicados}
        for politica, activa in sorted(estados.items()):
            print(f"  {politica}: {'ON' if activa else 'OFF'}")
        sin_decidir = [
            f"{t['esquema']}.{t['tabla']}" for t in tablas if t["grupo"] == "Decidir"
        ]
        if sin_decidir:
            print(f"  sin decidir (sin política): {', '.join(sin_decidir)}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
