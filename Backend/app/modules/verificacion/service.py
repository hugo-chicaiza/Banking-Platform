"""Verificación pública de documentos: un solo mecanismo para todos los tipos.

Para agregar un tipo se registra aquí su función, que recibe la conexión y el id del
documento y devuelve los campos que ese tipo publica.
"""

import logging
from collections.abc import Callable

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.database.entidad import (
    RegistroNoDisponible,
    en_entidad,
    entidades_activas,
)
from app.core.pdf.institucion import institucion_actual
from app.core.trazabilidad import log_evento
from app.modules.cuentas import certificados_libro
from app.modules.verificacion import codigos
from app.modules.verificacion.contratos import Contenido, DocumentoVerificado

logger = logging.getLogger(__name__)

TIPOS: dict[str, Callable[[Connection, int], Contenido | None]] = {
    certificados_libro.TIPO_DOCUMENTO: certificados_libro.publicar,
}


def verificar(codigo: str) -> DocumentoVerificado:
    """Sin sesión no hay entidad: el código se busca dentro de cada una activa, con su
    aislamiento puesto. Toda causa de rechazo responde lo mismo."""
    normalizado = codigos.normalizar(codigo)
    if normalizado is not None:
        try:
            entidades = entidades_activas()
        except RegistroNoDisponible:
            raise problema(
                503,
                "VERIFICACION_NO_DISPONIBLE",
                "La verificación no está disponible. Intente más tarde.",
            ) from None
        for entidad in entidades:
            with en_entidad(entidad), get_engine("cooperativa").connect() as conn:
                encontrado = codigos.buscar(conn, normalizado)
                if encontrado is None:
                    continue
                tipo, id_documento = encontrado
                publicar = TIPOS.get(tipo)
                contenido = publicar(conn, id_documento) if publicar else None
                if contenido is None:
                    log_evento(
                        logger,
                        "VERIFICACION_DOCUMENTO_INCONSISTENTE",
                        nivel=logging.ERROR,
                        entidad=entidad.id,
                        tipo=tipo,
                        documento=id_documento,
                    )
                    break
                log_evento(
                    logger,
                    "VERIFICACION_DOCUMENTO",
                    entidad=entidad.id,
                    tipo=tipo,
                    documento=id_documento,
                    estado=contenido.estado,
                )
                return DocumentoVerificado(
                    **contenido.model_dump(),
                    tipo=tipo,
                    entidad=institucion_actual(conn).nombre,
                )
    log_evento(logger, "VERIFICACION_DOCUMENTO_RECHAZADA", nivel=logging.WARNING)
    raise problema(404, "CODIGO_NO_VALIDO", "El código no es válido.")
