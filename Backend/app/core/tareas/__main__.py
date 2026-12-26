"""Comando de tareas programadas (E0-06).

    python -m app.core.tareas ejecutar <codigo>
    python -m app.core.tareas ejecutar <codigo> --por <usuario> --motivo "<por qué>"   # manual
    python -m app.core.tareas ejecutar <codigo> --entidad <id>   # solo en esa entidad

Sale 0 si la tarea corrió (o si otra instancia ya la estaba corriendo: no es un error),
1 si falló o se rechazó. Corre en cada entidad activa (las globales, una vez): el fallo de
una no detiene a las demás y deja la salida en 1. No imprime SQL, parámetros ni datos personales.
"""

import argparse
import json
import sys
from typing import TYPE_CHECKING

import pyodbc

if TYPE_CHECKING:
    from app.core.database.entidad import Entidad


def main(argv: list[str] | None = None) -> int:
    from app.core.tareas.registro import codigos

    ap = argparse.ArgumentParser(prog="python -m app.core.tareas")
    ap.add_argument("accion", choices=["ejecutar"])
    ap.add_argument("codigo", choices=codigos())
    ap.add_argument(
        "--por", default=None, help="quién la lanza a mano (sujeto de WorkOS o usuario)"
    )
    ap.add_argument("--motivo", default=None)
    ap.add_argument("--entidad", type=int, default=None)
    a = ap.parse_args(argv)
    # Antes de la primera conexión: sin el pool de ODBC, cerrar termina de verdad la sesión
    # (y libera sus bloqueos de aplicación). ATM-06 lo exige.
    pyodbc.pooling = False
    from app.core.config.logs import configurar_logging
    from app.core.config.settings import get_settings
    from app.core.database.entidad import en_entidad
    from app.core.tareas.catalogo import entidades_de

    s = get_settings()
    configurar_logging(s.log_level, s.log_formato)
    try:
        entidades = [e for e in entidades_de(a.codigo) if a.entidad in (None, e.id)]
    except Exception as exc:  # noqa: BLE001 - sin filtrar detalles del error
        _error(a.codigo, "FALLIDA", {"tipo": type(exc).__name__})
        return 1
    if not entidades:
        _error(a.codigo, "RECHAZADA", {"motivo": "no hay entidad donde ejecutarla"})
        return 1
    salida = 0
    for entidad in entidades:
        # Con una sola entidad la salida no cambia
        extra = {"entidad": entidad.id} if len(entidades) > 1 else {}
        with en_entidad(entidad):
            salida |= _en_la_entidad(a, entidad, extra)
    return salida


def _error(codigo: str, resultado: str, datos: dict) -> None:
    print(
        json.dumps({"codigo": codigo, "resultado": resultado, **datos}),
        file=sys.stderr,
    )


def _omitida(codigo: str, extra: dict) -> None:
    print(
        json.dumps(
            {
                "codigo": codigo,
                "resultado": "OMITIDA",
                "motivo": "módulo no contratado",
                **extra,
            }
        )
    )


def _en_la_entidad(a: argparse.Namespace, entidad: "Entidad", extra: dict) -> int:
    from app.core.tareas.catalogo import omitida, organizacion_de
    from app.core.tareas.ejecutor import TareaEnCurso, TareaRechazada, ejecutar
    from app.core.tareas.registro import APROBACIONES, TAREAS

    try:
        if omitida(a.codigo):
            _omitida(a.codigo, extra)
            return 0
        if a.codigo in APROBACIONES:
            from app.modules.aprobaciones.manejadores import registro_inicial
            from app.modules.aprobaciones.motores import motor
            from app.modules.aprobaciones.servicio import Servicio
            from app.modules.aprobaciones.tareas import (
                ejecutar as ejecutar_aprobaciones,
            )

            servicio = Servicio(
                motor("seguridad"), motor("cooperativa"), registro_inicial()
            )
            conteo = ejecutar_aprobaciones(
                servicio, organizacion_de(entidad), a.codigo, a.por, a.motivo
            )
        else:
            conteo = ejecutar(TAREAS[a.codigo], por=a.por, motivo=a.motivo)
    except TareaEnCurso:
        print(json.dumps({"codigo": a.codigo, "resultado": "EN_CURSO", **extra}))
        return 0
    except TareaRechazada as exc:
        _error(a.codigo, "RECHAZADA", {"motivo": str(exc), **extra})
        return 1
    except Exception as exc:  # noqa: BLE001 - sin filtrar detalles del error
        _error(a.codigo, "FALLIDA", {"tipo": type(exc).__name__, **extra})
        return 1
    print(
        json.dumps(
            {
                "codigo": a.codigo,
                "procesados": conteo.procesados,
                "modificados": conteo.modificados,
                "errores": conteo.errores,
                **extra,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
