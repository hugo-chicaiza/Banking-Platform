from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.core.api.schemas import CamelModel
from app.core.api.validaciones import CORREO, NOMBRE
from app.core.security.auth import Rol
from app.modules.clientes.service import validar_cedula_ecuatoriana
from app.modules.seguridad.funciones_schemas import AutorizacionFunciones
from app.modules.seguridad.schemas import AccesosEfectivos


class UsuarioSesion(CamelModel):
    """Respuesta de GET /api/v1/auth/me (AUT-04)."""

    id_usuario: str
    nombre: str
    email: str
    id_organizacion: str | None
    roles: list[str]
    permisos: list[str]
    id_agencia: str | None
    nombre_agencia: str | None = None
    ultima_conexion: datetime | None = None
    # Contratados por la entidad de la sesión, base incluidos
    modulos: list[str] = Field(default_factory=list)
    administrador_plataforma: bool = Field(
        default=False, exclude_if=lambda valor: not valor
    )
    accesos_secciones: AccesosEfectivos | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )
    autorizacion: AutorizacionFunciones | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )


class LogoutResponse(CamelModel):
    """Respuesta de POST /api/v1/auth/logout (AUT-03).

    El FE debe navegar a esta URL: cierra la sesión del Hosted UI de AuthKit y vuelve a
    la pantalla de login. Si no había sesión, es directamente la de login.
    """

    logout_url: str


class SesionAdministrativa(CamelModel):
    huella: str
    inicio_utc: datetime
    expira_utc: datetime


# --- AUT-05..09: usuarios internos (C-05) --------------------------------------------

EstadoAdministrable = Literal["Activo", "Inactivo", "Bloqueado"]
EstadoUsuario = Literal["Activo", "Inactivo", "Bloqueado", "Invitado"]
EstadoInvitacion = Literal["pending", "accepted", "expired", "revoked"]

_Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Nombre = Annotated[_Texto, StringConstraints(max_length=100)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=100,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]
# Lo que se ingresa en un alta
NombreNuevo = Annotated[Nombre, NOMBRE]
EmailNuevo = Annotated[Email, CORREO]
CodigoAgencia = Annotated[str, StringConstraints(pattern=r"^\d{3}$")]


def _cedula_valida(cedula: str) -> str:
    """Cédula ecuatoriana: provincia, tercer dígito y Módulo 10 (CLI-01)."""
    valida, motivo = validar_cedula_ecuatoriana(cedula)
    if not valida:
        raise ValueError(motivo)
    return cedula


Cedula = Annotated[str, AfterValidator(_cedula_valida)]


class BusquedaUsuarios(CamelModel):
    """Filtros de usuarios que se reciben exclusivamente en el cuerpo."""

    model_config = ConfigDict(extra="forbid")

    q: Annotated[str, StringConstraints(max_length=100)] | None = None
    nombre: Annotated[str, StringConstraints(max_length=100)] | None = None
    id_usuario: Annotated[int, Field(strict=True, ge=1, le=2147483647)] | None = None
    estado: EstadoUsuario | None = None
    id_agencia: CodigoAgencia | None = None
    rol: Rol | None = None
    vinculado: Annotated[bool, Field(strict=True)] | None = None
    page: Annotated[int, Field(strict=True, ge=1, le=1_000_000)] = 1
    page_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 20
    sort: Annotated[str, StringConstraints(max_length=40)] | None = None
    formato: Literal["csv"] | None = None


class BloqueoVigente(CamelModel):
    motivo: str
    fecha_bloqueo: datetime
    observaciones: str | None


class UsuarioResumen(CamelModel):
    """Item de AUT-05. Nunca incluye IntentosFallidos."""

    id_usuario: int
    username: str
    nombres: str
    apellidos: str
    email: str
    # Rol de la membresía en EnquoCoop (copia en Organizacion.Usuarios.RolesWorkOS)
    rol: str | None
    roles: list[str] = Field(default_factory=list)
    estado: EstadoUsuario
    id_agencia: str | None
    # KeyUsuario no nulo: ya aceptó la invitación e inició sesión
    vinculado: bool
    fecha_creacion: datetime


class UsuarioDetalle(UsuarioResumen):
    """Detalle (AUT-07) y respuesta de AUT-06, AUT-08 y AUT-09."""

    cedula: str
    ultimo_acceso: datetime | None
    # Solo si no está vinculado; null si no se consultó o WorkOS no respondió
    estado_invitacion: EstadoInvitacion | None = None
    bloqueo: BloqueoVigente | None = None


class PageUsuario(CamelModel):
    items: list[UsuarioResumen]
    page: int
    page_size: int
    total: int


class UsuarioCreate(CamelModel):
    """AUT-06. La contraseña no viaja: la define el usuario al aceptar la invitación."""

    model_config = ConfigDict(extra="forbid")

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
    id_agencia: CodigoAgencia
    rol: Rol
    id_agencias: list[CodigoAgencia] | None = Field(default=None, max_length=100)


class UsuarioUpdate(CamelModel):
    """AUT-08. Omitir conserva el valor. username y cedula no se editan."""

    model_config = ConfigDict(extra="forbid")

    nombres: Nombre | SkipJsonSchema[None] = None
    apellidos: Nombre | SkipJsonSchema[None] = None
    email: Email | SkipJsonSchema[None] = None
    estado: EstadoAdministrable | SkipJsonSchema[None] = None
    # Seguridad.Bloqueos.MotivoBloqueo varchar(30): obligatorio al bloquear
    motivo: Annotated[_Texto, StringConstraints(max_length=30)] | None = None
    observaciones: Annotated[_Texto, StringConstraints(max_length=300)] | None = None
    id_agencia: CodigoAgencia | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        if self.estado == "Bloqueado" and not self.motivo:
            raise ValueError("motivo es obligatorio al bloquear.")
        if self.motivo is not None and self.estado != "Bloqueado":
            raise ValueError("motivo solo aplica al bloquear.")
        campos = (
            self.nombres,
            self.apellidos,
            self.email,
            self.estado,
            self.id_agencia,
        )
        if all(valor is None for valor in campos):
            raise ValueError("No hay cambios.")
        return self


class RolUpdate(CamelModel):
    """AUT-09: conjunto completo de roles o formato legado de un rol."""

    model_config = ConfigDict(extra="forbid")

    rol: Rol | None = None
    roles: list[Rol] | None = Field(default=None, min_length=1, max_length=7)

    @model_validator(mode="after")
    def _validar_roles(self) -> Self:
        if (self.rol is None) == (self.roles is None):
            raise ValueError("Envíe rol o roles.")
        if self.roles is not None and len(set(self.roles)) != len(self.roles):
            raise ValueError("Los roles deben ser distintos.")
        return self
