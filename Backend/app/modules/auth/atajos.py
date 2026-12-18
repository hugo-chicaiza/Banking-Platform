"""Atajos personalizados de la pantalla de inicio, por usuario (SeguridadDB)."""

from typing import Annotated, Self

from pydantic import ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel

MAX_ATAJOS = 12
ClaveAtajo = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,40}$")]


class AtajosInicio(CamelModel):
    """Lista ordenada de claves de atajos guardados por el usuario."""

    atajos: list[str]
    maximo: int = MAX_ATAJOS


class AtajosInicioUpdate(CamelModel):
    """Reemplazo completo e idempotente de los atajos del usuario autenticado."""

    model_config = ConfigDict(extra="forbid")

    atajos: list[ClaveAtajo] = Field(max_length=MAX_ATAJOS)

    @model_validator(mode="after")
    def _sin_duplicados(self) -> Self:
        if len(set(self.atajos)) != len(self.atajos):
            raise ValueError("Los atajos no deben repetirse.")
        return self


def obtener(conn: Connection, usuario_id: int) -> AtajosInicio:
    """Devuelve las claves de atajos del usuario en el orden configurado."""
    claves = conn.scalars(
        text(
            "SELECT ClaveAtajo FROM Organizacion.UsuarioAtajoInicio "
            "WHERE UsuarioID = :id ORDER BY Orden ASC"
        ),
        {"id": usuario_id},
    )
    return AtajosInicio(atajos=[str(clave) for clave in claves])


def guardar(
    conn: Connection, usuario_id: int, datos: AtajosInicioUpdate
) -> AtajosInicio:
    """Reemplaza la lista ordenada de atajos del usuario autenticado."""
    try:
        activo = conn.execute(
            text(
                "SELECT UsuarioID FROM Organizacion.Usuarios WITH (UPDLOCK, HOLDLOCK) "
                "WHERE UsuarioID = :id AND Estado = 'Activo'"
            ),
            {"id": usuario_id},
        ).scalar()
        if activo is None:
            raise problema(
                403,
                "USUARIO_NO_REGISTRADO",
                "Su usuario no está registrado o no está activo.",
            )
        conn.execute(
            text("DELETE FROM Organizacion.UsuarioAtajoInicio WHERE UsuarioID = :id"),
            {"id": usuario_id},
        )
        if datos.atajos:
            conn.execute(
                text(
                    "INSERT INTO Organizacion.UsuarioAtajoInicio "
                    "(UsuarioID, ClaveAtajo, Orden) VALUES (:id, :clave, :orden)"
                ),
                [
                    {"id": usuario_id, "clave": clave, "orden": orden}
                    for orden, clave in enumerate(datos.atajos, start=1)
                ],
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return AtajosInicio(atajos=list(datos.atajos))
