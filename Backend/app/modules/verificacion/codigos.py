"""Códigos de verificación: 128 bits aleatorios; la base solo guarda su SHA-256."""

import re
from hashlib import sha256
from secrets import token_hex

from sqlalchemy import Connection, LargeBinary, column, insert, select, table

from app.core.database.entidad import id_actual

CODIGO = table(
    "CodigoVerificacion",
    column("IdEntidad"),
    column("HashCodigo", LargeBinary),
    column("Tipo"),
    column("IdDocumento"),
    schema="Seguridad",
)


def normalizar(codigo: str) -> str | None:
    """Acepta espacios, guiones y minúsculas. None si no tiene la forma de un código."""
    limpio = re.sub(r"[\s-]", "", codigo).upper()
    return limpio if re.fullmatch(r"[0-9A-F]{32}", limpio) else None


def agrupar(codigo: str) -> str:
    return "-".join(codigo[i : i + 4] for i in range(0, len(codigo), 4))


def _hash(codigo: str) -> bytes:
    return sha256(codigo.encode()).digest()


def emitir(conn: Connection, tipo: str, id_documento: int) -> str:
    """Registra un código nuevo del documento y lo devuelve: no se puede volver a leer."""
    codigo = token_hex(16).upper()
    conn.execute(
        insert(CODIGO).values(
            IdEntidad=id_actual(),
            HashCodigo=_hash(codigo),
            Tipo=tipo,
            IdDocumento=id_documento,
        )
    )
    return codigo


def buscar(conn: Connection, codigo: str) -> tuple[str, int] | None:
    fila = conn.execute(
        select(CODIGO.c.Tipo, CODIGO.c.IdDocumento).where(
            CODIGO.c.IdEntidad == id_actual(), CODIGO.c.HashCodigo == _hash(codigo)
        )
    ).first()
    return (str(fila.Tipo), int(fila.IdDocumento)) if fila is not None else None
