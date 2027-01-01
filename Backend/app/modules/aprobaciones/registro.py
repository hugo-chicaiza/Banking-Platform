"""Manejadores explicitos por operacion; el cliente no puede seleccionar codigo ejecutable."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol

from sqlalchemy import Connection, Engine

from app.core.api.errors import problema
from app.core.security.plataforma import es_administrador_id
from app.modules.aprobaciones.identidad import Actor

ROL_ADMIN = "ADMIN"
DIRECTORIO = "SEG-DIRECTORIO"
TIPO_DIRECTORIO = "Directorio"
EXCEPCION_MFA = "SEG-MFA-EXCEPCION"
ACCESO_PERSONAL = frozenset({DIRECTORIO, EXCEPCION_MFA})
# Los cambios de privilegios, parámetros sensibles y fondos judiciales
# conservan su permiso explícito también durante una recuperación.
APROBACION_EXPLICITA = frozenset(
    {
        "SEG-EXPORTAR",
        "CTA-RETENCION",
        "CTA-LIBERACION",
        "RET-EJECUTAR",
        "CON-PLANTILLA",
        "SEG-USUARIO-ROLES",
        "SEG-USUARIO-ALTA",
        "PAR-EDITAR",
        "PAR-CANCELAR",
    }
)


@dataclass(frozen=True)
class Objetivo:
    tipo: str
    id: str
    agencia: str | None


@dataclass(frozen=True)
class Plan:
    contenido: dict[str, Any]
    antes: dict[str, Any]
    despues: dict[str, Any]
    version: str


class Manejador(Protocol):
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan: ...

    def version(self, conn: Connection, objetivo: Objetivo) -> str: ...

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None: ...


class CorrelacionSolicitud(Protocol):
    """Vínculo opcional, escrito en la misma transacción que la solicitud."""

    def recuperar(self, conn: Connection) -> int | None: ...

    def vincular(self, conn: Connection, id_solicitud: int) -> None: ...


@dataclass(frozen=True)
class Operacion:
    codigo: str
    tipo_objetivo: str
    base: Literal["cooperativa", "seguridad"]
    roles_ejecucion: frozenset[str]
    permiso_aprobacion: str
    manejador: Manejador
    tabla_auditada: str | None = None
    evento_ejecucion: str | Callable[[dict[str, Any]], str] = "APR_OPERACION_EJECUTADA"
    solicitud_directa: bool = True
    permiso_ejecucion: str | None = None
    aplicar_con_aprobador: Callable[[Connection, Objetivo, int], None] | None = None
    solicitud_unica: bool = False
    # Otras operaciones que no pueden estar en curso a la vez sobre el mismo objetivo
    # (por ejemplo, programar y cancelar valores del mismo parametro y alcance).
    codigos_excluyentes: frozenset[str] = frozenset()
    aplicar_diferido: bool = False
    validar_aprobador: Callable[[Objetivo, int], None] | None = None
    contexto_aplicacion: Callable[[], AbstractContextManager[None]] | None = None
    cancelable_por_solicitante: bool = True
    cancelar_por_revocacion: bool = True
    aplicar_descarte: Callable[[Connection, dict[str, Any]], None] | None = None
    roles_aprobacion: frozenset[str] | None = None
    evento_solicitud: str | None = None
    # Codigos 4xx que describen una condicion temporal del objetivo: la solicitud
    # aprobada sigue en recuperacion (con limite) en lugar de quedar Fallida.
    rechazos_transitorios: frozenset[str] = frozenset()
    # Solo para operaciones con efectos fuera de la transaccion del comprobante
    # (por ejemplo, un proveedor externo). Devuelve True cuando confirma que ese
    # efecto no se produjo; sin esa confirmacion la solicitud nunca queda Fallida.
    confirmar_sin_efecto: (
        Callable[[Connection, Objetivo, dict[str, Any]], bool] | None
    ) = None
    solicitud_correlacionada: bool = False
    agencia_asignada: bool = False
    # Escribe un catálogo común a todas las cooperativas: además de lo anterior,
    # quien resuelve debe ser administrador de plataforma
    solo_plataforma: bool = False

    motor_privado: Callable[[], Engine] | None = None
    requiere_permiso_y_rol_aprobacion: bool = False
    comprobante: Callable[[Connection, dict[str, Any]], bytes | None] | None = None
    aplicar_con_decision: (
        Callable[[Connection, dict[str, Any], dict[str, Any]], None] | None
    ) = None

    comparacion_completa: Callable[[dict[str, Any]], bool] | None = None

    def permite_intervenir(self, actor: Actor, objetivo: str | None) -> bool:
        """En Directorio el afectado no propone, aprueba ni rechaza su movimiento."""
        return self.codigo not in ACCESO_PERSONAL or (
            bool(objetivo) and actor.global_admin and objetivo != str(actor.id_interno)
        )

    def permite_aprobar(self, actor: Actor) -> bool:
        if self.codigo in ACCESO_PERSONAL and not actor.global_admin:
            return False
        return self._permite_por_acceso(actor) and (
            not self.solo_plataforma or es_administrador_id(actor.id_interno)
        )

    def _permite_por_acceso(self, actor: Actor) -> bool:
        if self.requiere_permiso_y_rol_aprobacion:
            return (
                self.roles_aprobacion is not None
                and not self.roles_aprobacion.isdisjoint(actor.roles)
                and self.permiso_aprobacion in actor.permisos
            )
        if self.codigo in APROBACION_EXPLICITA:
            return self.permiso_aprobacion in actor.permisos
        # Para las demás operaciones se conserva la aprobación general de ADMIN.
        # La separacion de funciones (solicitante distinto), el alcance de agencia, la
        # version del objetivo y validar_aprobador siguen aplicandose en el servicio.
        if ROL_ADMIN in actor.roles:
            return True
        if self.roles_aprobacion is not None:
            return not self.roles_aprobacion.isdisjoint(actor.roles)
        return self.permiso_aprobacion in actor.permisos


class Registro:
    def __init__(self) -> None:
        self._operaciones: dict[tuple[str, str], Operacion] = {}

    def agregar(self, operacion: Operacion) -> None:
        llave = (operacion.codigo, operacion.tipo_objetivo)
        if llave in self._operaciones:
            raise ValueError("La operacion ya tiene un manejador registrado.")
        self._operaciones[llave] = operacion

    def buscar(self, codigo: str, tipo: str) -> Operacion | None:
        return self._operaciones.get((codigo, tipo))

    def obtener(self, codigo: str, tipo: str) -> Operacion:
        operacion = self.buscar(codigo, tipo)
        if operacion is None:
            raise problema(
                404, "OPERACION_NO_DISPONIBLE", "La operacion no esta disponible."
            )
        return operacion

    def operaciones(self) -> tuple[Operacion, ...]:
        return tuple(self._operaciones.values())
