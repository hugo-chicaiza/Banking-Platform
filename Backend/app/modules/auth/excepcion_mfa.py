"""Excepción de hardware por hasta 24 horas. No exime el segundo factor."""

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.entidad import id_actual
from app.modules.aprobaciones.registro import EXCEPCION_MFA, Objetivo, Operacion, Plan
from app.modules.auth.aprobacion_roles import validar_aprobador


class Excepcion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    horas: int = Field(strict=True, ge=1, le=24)
    motivo: str = Field(min_length=10, max_length=300)
    controles: str = Field(min_length=20, max_length=500)


class AprobarMfa:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        fila = conn.execute(
            text("""
            SELECT KeyUsuario,SolicitudMfa,RolesWorkOS FROM Organizacion.Usuarios WITH(UPDLOCK,HOLDLOCK)
            WHERE IdEntidad=:e AND UsuarioID=:u AND Estado='Activo' AND KeyUsuario IS NOT NULL
        """),
            {"e": id_actual(), "u": int(objetivo.id)},
        ).one_or_none()
        if fila is None:
            raise problema(409, "PERSONAL_NO_ACTIVO", "Se requiere personal activo.")
        from app.modules.auth.mfa_personal import admite_excepcion

        if not admite_excepcion(set((fila.RolesWorkOS or "").split(","))):
            raise problema(403, "SIN_PERMISO", "El perfil no admite la excepción.")
        from hashlib import sha256

        return sha256(str(tuple(fila)).encode()).hexdigest()

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = Excepcion.model_validate(contenido).model_dump()
        return Plan(datos, {}, datos, self.version(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = Excepcion.model_validate(contenido)
        if (
            conn.execute(
                text("""
            UPDATE Organizacion.Usuarios SET SolicitudMfa=:s,ControlesMfa=:c,
                ExcepcionMfaDesdeUTC=SYSUTCDATETIME(), ExcepcionMfaHasta=DATEADD(hour,:h,SYSUTCDATETIME())
            WHERE IdEntidad=:e AND UsuarioID=:u AND Estado='Activo' AND KeyUsuario<>:actor
        """),
                {
                    "e": id_actual(),
                    "u": int(objetivo.id),
                    "actor": solicitante,
                    "c": datos.controles,
                    "s": id_solicitud,
                    "h": datos.horas,
                },
            ).rowcount
            != 1
        ):
            raise problema(409, "EXCEPCION_INVALIDA", "Revise el destinatario.")


OPERACION_MFA = Operacion(
    EXCEPCION_MFA,
    "Personal",
    "seguridad",
    frozenset({"ADMIN"}),
    "seg:mfa:aprobar",
    AprobarMfa(),
    solicitud_directa=False,
    permiso_ejecucion="seg:mfa:solicitar",
    roles_aprobacion=frozenset({"ADMIN"}),
    requiere_permiso_y_rol_aprobacion=True,
    validar_aprobador=validar_aprobador,
)
