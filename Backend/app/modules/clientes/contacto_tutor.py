"""Contacto autorizado del menor para gestiones de Clientes."""

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.clientes.correo_principal import validar_dominio
from app.modules.clientes.relaciones import edad_en, edad_mayoria
from app.modules.clientes.schemas import EmailPrincipal
from app.modules.clientes.visibilidad import enmascarar_email

_email = TypeAdapter(EmailPrincipal)


class CorreoParaRevisar(CamelModel):
    correo: str
    revision: UUID


class ContactoTutor(CamelModel):
    estado: Literal["Propio", "Tutor", "Pendiente"]
    correo: str | None = None
    admite_tutor: bool = False


def _correo(conn: Connection, tutor: int, fecha: date) -> tuple[str, UUID]:
    fila = conn.execute(
        text("""
        SELECT Email, EmailRevision, FechaNacimiento
        FROM Clientes.Cliente WITH (HOLDLOCK)
        WHERE IdCliente=:id AND TipoCliente='Natural' AND Estado='Activo'
    """),
        {"id": tutor},
    ).first()
    if (
        fila is None
        or fila.FechaNacimiento is None
        or edad_en(fila.FechaNacimiento, fecha) < edad_mayoria(conn, fecha)
    ):
        raise problema(
            422,
            "TUTOR_SIN_CORREO",
            "Elige a un tutor adulto y activo con correo válido.",
        )
    try:
        correo = _email.validate_python(fila.Email)
    except ValidationError:
        raise problema(
            422, "TUTOR_SIN_CORREO", "El tutor debe tener un correo propio válido."
        ) from None
    validar_dominio(conn, correo, fecha)
    return correo, UUID(str(fila.EmailRevision))


def revisar(conn: Connection, tutor: int, fecha: date) -> CorreoParaRevisar:
    correo, revision = _correo(conn, tutor, fecha)
    return CorreoParaRevisar(correo=enmascarar_email(correo) or "", revision=revision)


def finalizar(conn: Connection, cliente: int, motivo: str) -> None:
    conn.execute(
        text("""
        UPDATE Clientes.ContactoTutor
        SET FinalizadoEn=SYSUTCDATETIME(), MotivoFin=:motivo
        WHERE IdCliente=:id AND FinalizadoEn IS NULL
    """),
        {"id": cliente, "motivo": motivo},
    )


def confirmar(
    conn: Connection,
    cliente: int,
    relacion: int,
    tutor: int,
    revision: UUID,
    actor: int,
    fecha: date,
) -> None:
    _, actual = _correo(conn, tutor, fecha)
    if actual != revision:
        raise problema(
            409,
            "CORREO_TUTOR_CAMBIO",
            "El correo cambió. Vuelve a consultarlo y confírmalo.",
        )
    propio = conn.execute(
        text("""
        SELECT Email FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK) WHERE IdCliente=:id
    """),
        {"id": cliente},
    ).scalar_one()
    if propio:
        raise problema(
            409, "CORREO_PROPIO_EXISTE", "El cliente ya tiene correo propio."
        )
    vigente = conn.execute(
        text("""
        SELECT 1 FROM Clientes.ContactoTutor
        WHERE IdCliente=:id AND IdRelacion=:relacion AND EmailRevision=:revision
          AND FinalizadoEn IS NULL
    """),
        {"id": cliente, "relacion": relacion, "revision": str(revision)},
    ).first()
    if vigente is not None:
        return
    finalizar(conn, cliente, "RECONFIRMADO")
    conn.execute(
        text("""
        INSERT Clientes.ContactoTutor(IdCliente,IdRelacion,EmailRevision,ConfirmadoPor)
        VALUES (:id,:relacion,:revision,:actor)
    """),
        {
            "id": cliente,
            "relacion": relacion,
            "revision": str(revision),
            "actor": actor,
        },
    )


def tutor_vigente(
    conn: Connection, cliente: int, fecha: date
) -> tuple[int, int] | None:
    filas = conn.execute(
        text("""
        SELECT IdRelacion,IdClienteRelacionado FROM Clientes.ClienteRelacion
        WHERE IdCliente=:id AND TipoRelacion='Tutor' AND FechaInicio<=:fecha
          AND (FechaFin IS NULL OR FechaFin>=:fecha)
    """),
        {"id": cliente, "fecha": fecha},
    ).all()
    return (
        (filas[0].IdRelacion, filas[0].IdClienteRelacionado)
        if len(filas) == 1
        else None
    )


def destinatario_delegado(conn: Connection, cliente: int, fecha: date) -> str | None:
    """Resuelve solo contacto operativo, comprobando edad y relación en cada uso."""
    titular = conn.execute(
        text("""
        SELECT Email,FechaNacimiento,TipoCliente,Estado FROM Clientes.Cliente WHERE IdCliente=:id
    """),
        {"id": cliente},
    ).first()
    if (
        titular is None
        or titular.Email
        or titular.TipoCliente != "Natural"
        or titular.Estado in ("Eliminado", "Cerrado")
        or titular.FechaNacimiento is None
        or edad_en(titular.FechaNacimiento, fecha) >= edad_mayoria(conn, fecha)
    ):
        return None
    tutor = tutor_vigente(conn, cliente, fecha)
    if tutor is None:
        return None
    fila = conn.execute(
        text("""
        SELECT t.EmailRevision FROM Clientes.ContactoTutor ct
        JOIN Clientes.ClienteRelacion r ON r.IdRelacion=ct.IdRelacion
        JOIN Clientes.Cliente t ON t.IdCliente=r.IdClienteRelacionado
        WHERE ct.IdCliente=:id AND ct.IdRelacion=:relacion AND ct.FinalizadoEn IS NULL
          AND ct.EmailRevision=t.EmailRevision AND t.TipoCliente='Natural' AND t.Estado='Activo'
          AND r.IdCliente=ct.IdCliente AND r.TipoRelacion='Tutor' AND r.FechaInicio<=:fecha
          AND (r.FechaFin IS NULL OR r.FechaFin>=:fecha)
    """),
        {"id": cliente, "relacion": tutor[0], "fecha": fecha},
    ).first()
    if fila is None:
        return None
    # Una política posterior puede invalidar una dirección que antes era admisible.
    try:
        correo, revision = _correo(conn, tutor[1], fecha)
    except HTTPException as exc:
        if exc.status_code == 422:
            return None
        raise
    return correo if revision == UUID(str(fila.EmailRevision)) else None
