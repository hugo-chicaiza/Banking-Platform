"""Diseño de ventanilla por entidad, representado como texto plano."""

from typing import Annotated, Literal

from pydantic import ConfigDict, StringConstraints, field_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.parametros.campos_adicionales import entidad_sesion

DEFAULT_TITULO = "Comprobante de ventanilla"


class DisenoComprobante(CamelModel):
    model_config = ConfigDict(extra="forbid")

    titulo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    pie: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None
    ) = None
    formato: Literal["ESTANDAR", "COMPACTO"] = "ESTANDAR"

    @field_validator("titulo", "pie")
    @classmethod
    def texto_valido(cls, valor: str | None) -> str | None:
        if valor is None:
            return valor
        if any(
            not caracter.isprintable() or ord(caracter) > 0xFFFF for caracter in valor
        ):
            raise ValueError("Use texto de una línea y sin caracteres de control.")
        return valor or None


_EXISTE = text("SELECT OBJECT_ID(N'Parametros.DisenoComprobante', N'U')")
_LEER = text("""
    SELECT Titulo AS titulo, Pie AS pie, Formato AS formato
    FROM Parametros.DisenoComprobante
    WHERE IdEntidad = :entidad AND Codigo = 'VENTANILLA'
""")
_GUARDAR = text("""
    UPDATE Parametros.DisenoComprobante WITH (UPDLOCK, SERIALIZABLE)
    SET Titulo = :titulo, Pie = :pie, Formato = :formato
    WHERE IdEntidad = :entidad AND Codigo = 'VENTANILLA';
    IF @@ROWCOUNT = 0
        INSERT Parametros.DisenoComprobante (IdEntidad, Codigo, Titulo, Pie, Formato)
        VALUES (:entidad, 'VENTANILLA', :titulo, :pie, :formato);
""")


def leer(conn: Connection) -> DisenoComprobante | None:
    if conn.execute(_EXISTE).scalar() is None:
        return None
    fila = conn.execute(_LEER, {"entidad": entidad_sesion()}).mappings().one_or_none()
    return DisenoComprobante.model_validate(fila) if fila is not None else None


def guardar(conn: Connection, datos: DisenoComprobante) -> None:
    if conn.execute(_EXISTE).scalar() is None:
        raise problema(
            503,
            "PERSONALIZACION_NO_DISPONIBLE",
            "La personalización no está habilitada.",
        )
    conn.execute(_GUARDAR, {"entidad": entidad_sesion(), **datos.model_dump()})
