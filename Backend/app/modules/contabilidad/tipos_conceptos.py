"""E2-04 (#373) · Tipos de asiento y conceptos contables: contrato sin lógica.

Cada operación responde 501 OPERACION_NO_HABILITADA hasta que lleguen la migración
(columnas RequiereAprobacion y Modulo de Contabilidad.TiposAsiento, eventos
CON_TIPO_ASIENTO_EDITADO y CON_CONCEPTO_EDITADO) y las reglas:

- un tipo automático con plantilla vigente no se desactiva (409);
- requiereAprobacion solo se acepta en tipos manuales (422);
- los tipos no se crean: los entrega el software;
- un concepto no se elimina: se desactiva.
"""

from typing import NoReturn

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad.schemas import (
    ConceptoContableCrear,
    ConceptoContableEditar,
    TipoAsientoEditar,
)


def _no_habilitada() -> NoReturn:
    raise problema(
        501,
        "OPERACION_NO_HABILITADA",
        "La operación aún no está habilitada en este ambiente.",
    )


def listar_tipos(conn: Connection) -> NoReturn:
    _no_habilitada()


def editar_tipo(conn: Connection, id_tipo: int, datos: TipoAsientoEditar) -> NoReturn:
    _no_habilitada()


def listar_conceptos(conn: Connection) -> NoReturn:
    _no_habilitada()


def crear_concepto(conn: Connection, datos: ConceptoContableCrear) -> NoReturn:
    _no_habilitada()


def editar_concepto(
    conn: Connection, id_concepto: int, datos: ConceptoContableEditar
) -> NoReturn:
    _no_habilitada()
