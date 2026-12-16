"""E4-08 (#386) · Inicio de la contabilidad: asiento de apertura o inicio desde cero.

Una instalación nueva no mueve dinero hasta que exista un asiento de apertura contabilizado
(asiento manual de tipo MANUAL_APERTURA, con aprobación) o el contador confirme que empieza
sin saldos iniciales. La confirmación es el parámetro booleano CON_INICIO_SIN_APERTURA.
"""

from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.contabilidad import repository

PARAMETRO = "CON_INICIO_SIN_APERTURA"


def exigir_apertura(conn: Connection) -> None:
    """La llaman las rutas que contabilizan operaciones, con el bloqueo tomado."""
    if not any(repository.estado_apertura(conn, PARAMETRO)):
        raise problema(
            409,
            "APERTURA_REQUERIDA",
            "Registre el asiento de apertura o confirme el inicio desde cero antes "
            "de operar.",
        )


def consultar(conn: Connection) -> dict[str, Any]:
    registrada, confirmada = repository.estado_apertura(conn, PARAMETRO)
    return {
        "asiento_registrado": registrada,
        "inicio_confirmado": confirmada,
        "requerida": not (registrada or confirmada),
    }


def confirmar_inicio_sin_apertura(conn: Connection, usuario: Usuario, ip: str) -> None:
    """POST /apertura/confirmacion: guarda la confirmación y su evento, o nada.

    Raises:
        HTTPException 409 APERTURA_YA_REGISTRADA, APERTURA_YA_CONFIRMADA
    """
    from app.modules.parametros import general
    from app.modules.parametros.service import hoy

    with (
        auditar(
            "CON_APERTURA",
            "Parametros.ParametroValor",
            usuario,
            ip,
            "Inicio de la contabilidad desde cero, sin asiento de apertura",
        ) as auditado,
        conn.begin(),
    ):
        # Con el bloqueo no se aprueba un asiento de apertura entre la lectura y el
        # guardado, ni se confirma dos veces.
        repository.bloquear_contabilizacion(conn)
        registrada, confirmada = repository.estado_apertura(conn, PARAMETRO)
        if registrada:
            raise problema(
                409,
                "APERTURA_YA_REGISTRADA",
                "Ya existe un asiento de apertura contabilizado.",
            )
        if confirmada:
            raise problema(
                409,
                "APERTURA_YA_CONFIRMADA",
                "El inicio desde cero ya está confirmado.",
            )
        id_valor = general.programar(
            conn, PARAMETRO, "true", hoy(), actor=usuario.id_usuario
        )
        auditado.id_registro = str(id_valor)
        auditado.confirmar(conn)
