"""Cuántas acciones por minuto admite cada persona en Notificaciones.

Complementa el límite por IP de la plataforma: quien se excede no frena a su oficina.
Cuenta por proceso, igual que aquel; compartirlo entre instancias es NFU-I03.2.
"""

import logging
import math
from typing import Annotated, Literal

from fastapi import Depends, HTTPException

from app.core.api.rate_limit import contador
from app.core.security.auth import Usuario, require_auth

logger = logging.getLogger(__name__)

Grupo = Literal["acciones", "adjuntos", "consultas"]
# Subir un PDF cuesta más: se analiza y se cifra. Las consultas son las que muestran datos
# de clientes: sin máximo, una sola persona podría recorrerlos todos
POR_MINUTO: dict[Grupo, int] = {"acciones": 30, "adjuntos": 10, "consultas": 60}


def contar(usuario: Usuario, grupo: Grupo) -> None:
    """Responde 429 si la persona ya llegó a su máximo del último minuto."""
    clave = (
        f"{usuario.id_organizacion}/{usuario.id_usuario}",
        f"notificaciones-{grupo}",
    )
    espera = contador.registrar(clave, POR_MINUTO[grupo])
    if espera is None:
        return
    logger.warning(
        "limite por persona excedido grupo=%s usuario=%s",
        grupo,
        # Un rechazo no consulta la base
        usuario.interno(solo_si_leido=True),
    )
    raise HTTPException(
        status_code=429,
        detail={
            "code": "DEMASIADAS_SOLICITUDES",
            "message": "Demasiadas solicitudes. Intente más tarde.",
        },
        headers={"Retry-After": str(math.ceil(espera))},
    )


def acciones(usuario: Annotated[Usuario, Depends(require_auth)]) -> None:
    contar(usuario, "acciones")


def adjuntos(usuario: Annotated[Usuario, Depends(require_auth)]) -> None:
    contar(usuario, "adjuntos")


def consultas(usuario: Annotated[Usuario, Depends(require_auth)]) -> None:
    contar(usuario, "consultas")
