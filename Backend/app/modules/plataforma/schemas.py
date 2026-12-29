from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.api.schemas import CamelModel
from app.core.api.validaciones import RAZON_SOCIAL
from app.modules.auth.schemas import (
    Cedula,
    CodigoAgencia,
    EmailNuevo,
    NombreNuevo,
    UsuarioDetalle,
)
from app.modules.organizacion.schemas import EstadoEntidad, RucEntidad, TextoEntidad


class EntidadPlataforma(CamelModel):
    id_entidad: int
    # Nulos solo en la entidad 1 mientras no se carguen
    nombre: str | None
    ruc: str | None
    estado: EstadoEntidad
    organizacion_pendiente: bool


class _Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EntidadAlta(_Entrada):
    nombre: Annotated[TextoEntidad, RAZON_SOCIAL]
    ruc: RucEntidad


class EntidadCambio(_Entrada):
    """Omitir conserva el valor."""

    nombre: TextoEntidad | None = None
    ruc: RucEntidad | None = None
    estado: EstadoEntidad | None = None


class ModuloCatalogo(CamelModel):
    codigo: str
    nombre: str
    base: bool
    dependencias: list[str]


class ModulosEntidad(CamelModel):
    id_entidad: int
    modulos: list[str]


class ModulosEntrada(_Entrada):
    """El conjunto contratado completo; los base se incluyen siempre."""

    modulos: list[str] = Field(max_length=100)


class PrimerAdministradorEntrada(CamelModel):
    """Datos del primer administrador de la cooperativa al inicializar la entidad."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=3,
            max_length=50,
            pattern=r"^[A-Za-z0-9._-]+$",
        ),
    ]
    nombres: NombreNuevo
    apellidos: NombreNuevo
    email: EmailNuevo
    cedula: Cedula
    id_agencia: CodigoAgencia | None = None


class EntidadInicializada(CamelModel):
    entidad: EntidadPlataforma
    sembrada: bool
    administrador: UsuarioDetalle
