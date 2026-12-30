"""Política institucional explícita para los perfiles reconocidos por el backend."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.security.auth import ROLES, Rol


class PoliticaRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    excepcion_passkey: set[Rol] = Field(default_factory=set)
    niveles: dict[Rol, Annotated[int, Field(strict=True, ge=1)]]
    privilegiados: set[Rol]
    incompatibles: list[tuple[Rol, Rol]]

    @model_validator(mode="after")
    def politica_completa(self) -> "PoliticaRoles":
        faltantes = set(ROLES) - set(self.niveles)
        if faltantes - {"CUMPLIMIENTO"}:
            raise ValueError("La jerarquía debe cubrir todos los roles vigentes.")
        if self.privilegiados.intersection(faltantes) or any(
            set(par).intersection(faltantes) for par in self.incompatibles
        ):
            raise ValueError("La política menciona un rol sin nivel configurado.")
        if self.excepcion_passkey & ({"ADMIN"} | self.privilegiados | faltantes):
            raise ValueError("El perfil requiere hardware.")
        pares = {frozenset(par) for par in self.incompatibles}
        if len(pares) != len(self.incompatibles) or any(len(par) != 2 for par in pares):
            raise ValueError("Cada incompatibilidad debe unir dos roles distintos.")
        return self

    def requiere_aprobacion(
        self, actor: Sequence[str], actuales: Sequence[str], nuevos: Sequence[str]
    ) -> bool:
        anteriores, propuestos = set(actuales), set(nuevos)
        if (anteriores | propuestos).difference(self.niveles):
            raise problema(
                409, "ROLES_DESINCRONIZADOS", "Revise los roles del usuario."
            )
        nivel = max(
            (valor for rol, valor in self.niveles.items() if rol in actor), default=0
        )
        # Protege además la edición de un objetivo que ya tiene un nivel superior.
        if any(
            valor > nivel
            for rol, valor in self.niveles.items()
            if rol in anteriores or rol in propuestos
        ):
            raise problema(
                422, "NIVEL_INSUFICIENTE", "El nivel del actor es insuficiente."
            )
        if any(a in propuestos and b in propuestos for a, b in self.incompatibles):
            raise problema(422, "ROLES_INCOMPATIBLES", "Los roles son incompatibles.")
        return bool(self.privilegiados & (propuestos - anteriores))


CLAVE = "SEG_POLITICA_ROLES"


class Configuracion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    activa: bool
    recuperar_correo: bool
    permiso: str = Field(max_length=128, pattern=r"^[a-zA-Z0-9_:.\-]*$")
    politica: PoliticaRoles | None

    @model_validator(mode="after")
    def completa(self) -> "Configuracion":
        if self.activa and (not self.permiso or self.politica is None):
            raise ValueError("Falta política o permiso.")
        return self


def institucional() -> Configuracion:
    from app.core.database.db import get_engine
    from app.modules.parametros.general import valor

    apagada = Configuracion(
        activa=False, recuperar_correo=False, permiso="", politica=None
    )
    if not get_settings().cooperativa_db_server:
        return apagada
    try:
        with get_engine("cooperativa").connect() as conn:
            dato = valor(
                conn, CLAVE, datetime.now(ZoneInfo("America/Guayaquil")).date()
            )
        return Configuracion.model_validate_json(str(dato))
    except HTTPException as error:
        if (
            error.status_code == 404
            and isinstance(error.detail, dict)
            and error.detail.get("code") == "VALOR_NO_DISPONIBLE"
        ):
            return apagada
        raise
    except (ValidationError, SQLAlchemyError):
        raise problema(
            503,
            "POLITICA_ROLES_NO_CONFIGURADA",
            "Política institucional no disponible.",
        ) from None


def vigente() -> PoliticaRoles:
    try:
        return PoliticaRoles.model_validate_json(
            get_settings().e104_politica_roles or ""
        )
    except ValidationError:
        raise problema(
            503,
            "POLITICA_ROLES_NO_CONFIGURADA",
            "La política de roles no está disponible.",
        ) from None


def para_operaciones() -> PoliticaRoles | None:
    """La configuración puede prepararse antes de la activación institucional."""
    return vigente() if get_settings().e104_politica_roles_activa else None


def nivel_auditado(roles: Sequence[str]) -> int | None:
    """Nivel efectivo de la politica vigente, sin inferir un valor sin politica."""
    if not get_settings().e104_politica_roles:
        return None
    return max(
        (nivel for rol, nivel in vigente().niveles.items() if rol in roles),
        default=None,
    )
