"""Directorio simulado por entidad. Solo se consumen decisiones firmes de la cola."""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from time import sleep
from typing import Any, Literal, Self

from fastapi import HTTPException
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from sqlalchemy import Connection, Row, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.validaciones import ALMACENADO
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.security.auth import Rol, Usuario, codigo_agencia, normalizar_roles
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import en_traza_vigente, log_evento, trace_id
from app.integrations.workos_client import get_organizacion_id
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.congelacion import verificar
from app.modules.aprobaciones.registro import (
    DIRECTORIO,
    TIPO_DIRECTORIO,
    Objetivo,
    Operacion,
    Plan,
)
from app.modules.aprobaciones.servicio import Servicio
from app.modules.auth import (
    acceso_personal,
    agencias,
    agencias_repository,
    aprobacion_alta,
    aprobacion_roles,
    politica_roles,
    repository,
    service,
)
from app.modules.auth.schemas import UsuarioCreate
from app.modules.caja.repository import jornada_abierta_de_usuario
from app.modules.organizacion.repository import CorteOcupado
from app.modules.seguridad import segregacion

CODIGO = DIRECTORIO
PERMISO = "seg:directorio:solicitar"


class Movimiento(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accion: Literal["Alta", "Cambio", "Baja"]
    alta: UsuarioCreate | None = None
    usuario: int | None = Field(None, gt=0)
    roles: list[Rol] | None = Field(None, min_length=1, max_length=8)
    desde: AwareDatetime | None = None
    hasta: AwareDatetime | None = None
    soporte: bool = False

    @model_validator(mode="after")
    def coherente(self) -> Self:
        if self.accion == "Alta":
            if not self.alta or self.usuario or self.roles:
                raise ValueError(
                    "El alta requiere los datos de invitación y su rol inicial."
                )
        elif not self.usuario or self.alta:
            raise ValueError("Indique el identificador institucional.")
        if self.accion == "Baja" and any(
            (self.roles, self.soporte, self.desde, self.hasta)
        ):
            raise ValueError("La baja es inmediata.")
        if self.accion == "Cambio" and not self.roles:
            raise ValueError("Incluya todos los roles de destino.")
        if self.roles and len(self.roles) != len(set(self.roles)):
            raise ValueError("Roles duplicados.")
        if self.soporte and not (self.desde and self.hasta):
            raise ValueError("El soporte externo requiere un periodo acotado.")
        if self.desde and self.hasta and self.desde >= self.hasta:
            raise ValueError("Vigencia inválida.")
        return self

    def objetivo(self) -> Objetivo:
        clave = (
            aprobacion_alta.objetivo(self.alta).id if self.alta else str(self.usuario)
        )
        return Objetivo(TIPO_DIRECTORIO, clave, None)


_VIGENCIA = frozenset({"desde", "hasta", "soporte"})


def _conservar_vigencia(
    contenido: dict[str, Any], antes: dict[str, Any]
) -> dict[str, Any]:
    """Un cambio que solo trae roles lleva a la decisión la vigencia actual.

    Con cualquiera de los tres campos, la vigencia enviada reemplaza a la anterior.
    """
    if contenido["accion"] != "Cambio" or _VIGENCIA & contenido.keys():
        return contenido
    return {**contenido, **{campo: antes[campo] for campo in _VIGENCIA}}


def _validar_solicitud(conn: Connection, m: Movimiento, antes: dict[str, Any]) -> None:
    if m.accion == "Baja":
        # Retirar el acceso no espera por solicitudes de roles ni por la política.
        return
    # Sin política, la decisión quedaría aprobada y sin poder aplicarse.
    politica_roles.vigente()
    destino = m.objetivo().id
    if m.alta:
        service.impedir_solicitud_duplicada(conn, aprobacion_alta.TIPO, destino)
        return
    service.impedir_solicitud_duplicada(conn, aprobacion_roles.TIPO, destino)
    roles = m.roles or []
    if "ADMIN" in roles and "ADMIN" not in antes["roles"]:
        raise problema(
            422,
            "ADMIN_POR_SEPARADO",
            "Solicite el rol Administrador desde el cambio de roles del usuario.",
        )
    if len(roles) > 1 and not service._cargar(conn, int(destino))["KeyUsuario"]:
        raise _sin_vinculo()


def _sin_vinculo() -> HTTPException:
    return problema(
        409,
        "USUARIO_PENDIENTE_DE_VINCULO",
        "El usuario debe aceptar su invitación antes de recibir varios roles.",
    )


def _independiente(objetivo: Objetivo, actor: int) -> None:
    if objetivo.id == str(actor):
        raise problema(
            403, "AUTOGESTION_NO_PERMITIDA", "No puede modificar su propio acceso."
        )


@dataclass(frozen=True)
class _Autoria:
    """Quién ejecuta el movimiento y quiénes lo decidieron (UsuarioID)."""

    solicitante: int | None
    aprobador: int | None
    # KeyUsuario de quien ejecuta: `sys` en la tarea o quien sincroniza a mano. None: lo
    # ejecuta el aprobador al decidir
    ejecutor: str | None = None


@en_traza_vigente()
def _finalizar(
    conn: Connection, usuario: int, solicitud: int, accion: str, autoria: _Autoria
) -> None:
    conn.execute(
        text("""
        UPDATE Seguridad.DirectorioPersonal SET UsuarioID=:u,AplicadoUTC=SYSUTCDATETIME()
        WHERE IdEntidad=:e AND IdSolicitud=:s
    """),
        {"e": id_actual(), "u": usuario, "s": solicitud},
    )
    audit.registrar_en_transaccion(
        conn,
        audit.EventoAuditoria(
            accion="SEG_DIRECTORIO",
            tabla="Organizacion.Usuarios",
            id_registro=str(usuario),
            resultado="Exitoso",
            usuario=autoria.aprobador if autoria.ejecutor is None else None,
            sujeto=autoria.ejecutor,
            ip=None,
            descripcion=f"Directorio {accion}, solicitud {solicitud}",
            correlacion=trace_id(),
            cambios={
                "solicitud": solicitud,
                "accion": accion,
                "solicitante": autoria.solicitante,
                "aprobador": autoria.aprobador,
            },
        ),
    )


def _fecha_utc(valor: datetime | None) -> str | None:
    if valor is None:
        return None
    return (
        valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor.astimezone(UTC)
    ).isoformat()


def _despues(m: Movimiento, antes: dict[str, Any]) -> dict[str, Any]:
    if m.accion == "Baja":
        # El instante real solo existe al ejecutar la baja.
        return {
            **antes,
            "accion": "Baja",
            "roles": [],
            "estado": "Inactivo",
            "hasta": None,
            "finInmediato": True,
            "revocarAgencias": True,
        }
    destino: dict[str, Any] = {
        **antes,
        "accion": m.accion,
        "roles": m.roles,
        "desde": m.desde.isoformat() if m.desde else None,
        "hasta": m.hasta.isoformat() if m.hasta else None,
        "soporte": m.soporte,
    }
    if m.alta:
        destino = {
            **destino,
            "existe": True,
            "estado": "Invitado",
            "roles": [m.alta.rol],
            "agencia": m.alta.id_agencia,
            "agencias": m.alta.id_agencias
            if m.alta.id_agencias is not None
            else [m.alta.id_agencia],
        }
    return destino


class _AccesoAnterior(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[Rol]
    desde: AwareDatetime | None
    hasta: AwareDatetime | None
    soporte: bool = Field(strict=True)
    estado: str = Field(min_length=1)
    agencia: str | None


def _expiracion(m: Movimiento, antes: dict[str, Any]) -> bool:
    if not m.hasta or m.hasta > datetime.now(UTC):
        return False
    if m.accion == "Cambio":
        previo = _AccesoAnterior.model_validate(antes)
        if (
            previo.estado == "Activo"
            and m.roles == previo.roles
            and m.soporte == previo.soporte
            and m.desde == previo.desde
            and (previo.hasta is None or m.hasta < previo.hasta)
        ):
            return True
    raise problema(409, "VIGENCIA_AGOTADA", "El periodo solicitado venció.")


def _completo(congelado: dict[str, Any]) -> bool:
    """Solo usa la evidencia congelada y verificada, nunca el estado de hoy."""
    antes = congelado.get("antes")
    if not isinstance(antes, dict):
        return False
    try:
        m = Movimiento.model_validate(congelado.get("cambio"), context=ALMACENADO)
        if m.alta:
            if antes != {"existe": False}:
                return False
        else:
            _AccesoAnterior.model_validate(antes)
    except ValidationError:
        return False
    esperado = _despues(m, antes)
    try:
        if _expiracion(m, antes):
            esperado["expiracionRetroactiva"] = True
    except HTTPException:
        return False
    return congelado.get("despues") == esperado


class Directorio:
    def _foto(self, conn: Connection, objetivo: Objetivo) -> tuple[dict[str, Any], str]:
        if not objetivo.id.isdecimal():
            return {"existe": False}, "alta"
        fila = conn.execute(
            text("""
            SELECT KeyUsuario,Estado,RolesWorkOS,AgenciaID,VigenteDesdeUTC,VigenteHastaUTC,SoporteTemporal
            FROM Organizacion.Usuarios WITH(UPDLOCK,HOLDLOCK)
            WHERE IdEntidad=:e AND UsuarioID=:u AND BajaPersonalUTC IS NULL AND ISNULL(KeyUsuario,'')<>'sys'
        """),
            {"e": id_actual(), "u": int(objetivo.id)},
        ).one_or_none()
        if not fila:
            raise service._no_encontrado()
        _, estado, roles, agencia, desde, hasta, soporte = fila
        antes = {
            "estado": estado,
            "roles": list(normalizar_roles((roles or "").split(","), None)),
            "agencia": codigo_agencia(agencia),
            "desde": _fecha_utc(desde),
            "hasta": _fecha_utc(hasta),
            "soporte": bool(soporte),
        }
        return antes, sha256(str(tuple(fila)).encode()).hexdigest()

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return self._foto(conn, objetivo)[1]

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        m = Movimiento.model_validate(contenido)
        if m.objetivo() != objetivo:
            raise problema(409, "OBJETIVO_INVALIDO", "El destino no coincide.")
        if m.alta:
            service.comprobar_alta_disponible(conn, m.alta)
            segregacion.validar_asignacion(conn, (m.alta.rol,))
        antes, version = self._foto(conn, objetivo)
        contenido = _conservar_vigencia(contenido, antes)
        m = Movimiento.model_validate(contenido)
        _validar_solicitud(conn, m, antes)
        expirar = _expiracion(m, antes)
        if m.roles and not expirar:
            segregacion.validar_asignacion(conn, m.roles)
        despues = _despues(m, antes)
        if expirar:
            despues["expiracionRetroactiva"] = True
        return Plan(contenido, antes, despues, version)

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        m = Movimiento.model_validate(contenido, context=ALMACENADO)
        if m.objetivo() != objetivo:
            raise problema(409, "OBJETIVO_INVALIDO", "El destino no coincide.")
        params = {
            "e": id_actual(),
            "s": id_solicitud,
            "u": m.usuario,
            "actor": solicitante,
        }
        conn.execute(
            text("""
            INSERT Seguridad.DirectorioPersonal(IdEntidad,IdSolicitud,UsuarioID) VALUES(:e,:s,:u)
        """),
            params,
        )
        if m.accion == "Baja" and m.usuario:
            # El corte local no depende de la disponibilidad de WorkOS.
            if (
                conn.execute(
                    text("""
                UPDATE Organizacion.Usuarios SET Estado='Inactivo',BajaPersonalUTC=SYSUTCDATETIME(),
                    RolesWorkOS=NULL,VigenteHastaUTC=SYSUTCDATETIME()
                WHERE IdEntidad=:e AND UsuarioID=:u AND BajaPersonalUTC IS NULL
                  AND ISNULL(KeyUsuario,'') NOT IN ('sys',:actor)
            """),
                    params,
                ).rowcount
                != 1
            ):
                raise problema(409, "BAJA_INVALIDA", "No se pudo aplicar la baja.")
            conn.execute(
                text("""
                UPDATE Organizacion.UsuarioAgencia SET Activo=0 WHERE IdEntidad=:e AND UsuarioID=:u
            """),
                params,
            )
            acceso_personal.evento(conn, m.usuario, "Baja", True)
            # La baja se ejecuta dentro de la decisión de quien aprueba
            decision = conn.execute(
                text("""
                SELECT IdInternoSolicitante,IdInternoResolutor
                FROM Seguridad.SolicitudAprobacion WHERE IdEntidad=:e AND IdSolicitud=:s
            """),
                params,
            ).first()
            _finalizar(
                conn,
                m.usuario,
                id_solicitud,
                m.accion,
                _Autoria(
                    decision.IdInternoSolicitante if decision else None,
                    decision.IdInternoResolutor if decision else None,
                ),
            )


OPERACION_DIRECTORIO = Operacion(
    CODIGO,
    TIPO_DIRECTORIO,
    "seguridad",
    frozenset({"ADMIN"}),
    "seg:directorio:aprobar",
    Directorio(),
    solicitud_directa=False,
    permiso_ejecucion=PERMISO,
    roles_aprobacion=frozenset({"ADMIN"}),
    requiere_permiso_y_rol_aprobacion=True,
    validar_aprobador=_independiente,
    comparacion_completa=_completo,
)


def _utc(valor: datetime | None) -> datetime | None:
    return valor.astimezone(UTC).replace(tzinfo=None) if valor else None


def _expirar(
    conn: Connection, usuario: int, solicitud: int, hasta: datetime, autoria: _Autoria
) -> None:
    resultado = conn.execute(
        text("""
        UPDATE Organizacion.Usuarios SET VigenteHastaUTC=:h
        WHERE IdEntidad=:e AND UsuarioID=:u AND Estado='Activo'
          AND :h<=SYSUTCDATETIME()
          AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>:h)
          AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<:h)
        """),
        {"e": id_actual(), "u": usuario, "h": _utc(hasta)},
    )
    if resultado.rowcount != 1:
        raise problema(409, "VIGENCIA_AGOTADA", "Revise la vigencia.")
    acceso_personal.evento(conn, usuario, "Cambio", True)
    _finalizar(conn, usuario, solicitud, "Cambio", autoria)


def _solicitud_ejecutada(conn: Connection, solicitud: int) -> Row[Any] | None:
    return conn.execute(
        text("""
        SELECT s.Contenido,s.HashContenido,s.SolicitadoPor,s.ResueltoPor,s.IdObjetivo,
               s.IdInternoSolicitante,s.IdInternoResolutor,s.IdEncargo
        FROM Seguridad.DirectorioPersonal d WITH(UPDLOCK,HOLDLOCK)
        JOIN Seguridad.SolicitudAprobacion s ON s.IdEntidad=d.IdEntidad AND s.IdSolicitud=d.IdSolicitud
        JOIN Seguridad.AprobacionAplicada a ON a.IdEntidad=s.IdEntidad AND a.IdSolicitud=s.IdSolicitud
          AND a.IdOrganizacion=s.IdOrganizacion AND a.HashContenido=s.HashContenido
          AND a.CodigoTransaccion COLLATE Latin1_General_100_BIN2=s.CodigoTransaccion
        WHERE d.IdEntidad=:e AND d.IdSolicitud=:s AND d.AplicadoUTC IS NULL
          AND s.Estado='Ejecutada' AND s.CodigoTransaccion='SEG-DIRECTORIO' AND s.IdOrganizacion=:org
    """),
        {"e": id_actual(), "s": solicitud, "org": get_organizacion_id()},
    ).one_or_none()


def _sincronizar(solicitud: int, ejecutor: str = SUJETO_SISTEMA) -> bool:
    deshacer: service.Deshacer = []
    try:
        with (
            get_engine("cooperativa").connect() as coop,
            get_engine("seguridad").begin() as conn,
        ):
            service.bloquear_corte_caja(coop)
            service._serializar_cambios_administrativos(conn)
            fila = _solicitud_ejecutada(conn, solicitud)
            if not fila:
                return False
            autoria = _Autoria(
                fila.IdInternoSolicitante, fila.IdInternoResolutor, ejecutor
            )
            decision = verificar(fila.Contenido, bytes(fila.HashContenido))
            m = Movimiento.model_validate(decision["cambio"], context=ALMACENADO)
            destino = m.objetivo()
            if destino.id != fila.IdObjetivo:
                raise problema(409, "OBJETIVO_INVALIDO", "El destino no coincide.")
            antes, version = Directorio()._foto(conn, destino)
            if version != decision["version"]:
                raise problema(
                    409, "SOLICITUD_DESACTUALIZADA", "Revise el cambio aprobado."
                )
            if fila.IdEncargo is not None or fila.SolicitadoPor == fila.ResueltoPor:
                raise problema(
                    403,
                    "DECISION_NO_DIRECTA",
                    "Se requiere una decisión directa e independiente.",
                )
            origen = identidad.vigente(fila.SolicitadoPor, get_organizacion_id())
            aprobador = identidad.vigente(fila.ResueltoPor, get_organizacion_id())
            Servicio.puede_solicitar(origen, OPERACION_DIRECTORIO, destino)
            if (
                origen.id_interno != fila.IdInternoSolicitante
                or aprobador.id_interno != fila.IdInternoResolutor
                or not OPERACION_DIRECTORIO.permite_aprobar(aprobador)
                or origen.id_interno == aprobador.id_interno
            ):
                raise problema(403, "SIN_PERMISO", "La decisión perdió vigencia.")
            for persona in (origen, aprobador):
                _independiente(destino, persona.id_interno)
            actor = Usuario(
                origen.sujeto,
                "",
                origen.organizacion,
                origen.nombre or "",
                "",
                origen.roles,
                tuple(origen.permisos),
                id_interno=origen.id_interno,
            )
            politica = politica_roles.vigente()
            expirar = _expiracion(m, antes)
            marcada = isinstance(decision.get("despues"), dict) and (
                decision["despues"].get("expiracionRetroactiva") is True
            )
            if expirar != marcada or (
                expirar and (decision.get("antes") != antes or not _completo(decision))
            ):
                raise problema(409, "VIGENCIA_AGOTADA", "El periodo solicitado venció.")
            if m.alta:
                alta = m.alta
                politica.requiere_aprobacion(actor.roles, (), (alta.rol,))
                aprobacion_alta._validar_alta(
                    conn, alta, aprobacion_alta.objetivo(alta)
                )
                if service._invitaciones_pendientes(
                    alta.email
                ) or service._usuario_workos(alta.email):
                    raise problema(
                        409,
                        "IDENTIDAD_EXISTENTE",
                        "Revise el vínculo antes de invitar.",
                    )
                usuario = service.insertar_alta(conn, alta, actor)
                invitacion = service._invitar(alta.email, alta.rol, actor)
                deshacer.append(lambda: service._revocar_invitacion(invitacion.id))
            elif m.usuario and m.roles:
                usuario = m.usuario
                actual = service._cargar(conn, usuario, bloquear=True)
                anteriores = service._roles(actual)
                service.impedir_edicion_durante_recuperacion(
                    conn, usuario, quita_roles=set(m.roles) < set(anteriores)
                )
                if jornada_abierta_de_usuario(coop, usuario, bloquear=False):
                    raise problema(
                        409, "CAMBIO_NO_DISPONIBLE", "Cierre primero la jornada."
                    )
                # Expirar no asigna roles ni agencias. Una asignación incoherente no
                # debe impedir el retiro del acceso. El nivel del actor sí se exige.
                politica.requiere_aprobacion(
                    actor.roles, anteriores, () if expirar else m.roles
                )
                if not expirar:
                    segregacion.validar_asignacion(conn, m.roles)
                    agencias.validar_matriz(
                        m.roles,
                        agencias_repository.asignaciones(conn, usuario),
                        codigo_agencia(actual["AgenciaID"]),
                    )
                if expirar or "ADMIN" not in m.roles:
                    service._validar_ultimo_admin(conn, actual)
                if expirar and m.hasta is not None:
                    _expirar(conn, usuario, solicitud, m.hasta, autoria)
                    return True
                # Invitado: sin aceptar se reemplaza la invitación, que lleva un solo
                # rol; si ya aceptó y no ha ingresado, se actualiza su membresía.
                key = actual["KeyUsuario"] or service._resolver_sin_vinculo(
                    conn, actual
                )
                if not key and len(m.roles) > 1:
                    raise _sin_vinculo()
                if "ADMIN" in anteriores:
                    service._exigir_administrador_en_proveedor(key, tuple(m.roles))
                repository.actualizar_rol(conn, usuario, ",".join(m.roles))
                if key or set(m.roles) != set(anteriores):
                    service._aplicar_rol_en_workos(
                        actual, key, tuple(m.roles), actor, deshacer
                    )
            else:
                return False
            conn.execute(
                text("""
                UPDATE Organizacion.Usuarios SET VigenteDesdeUTC=:d,VigenteHastaUTC=:h,SoporteTemporal=:t
                WHERE IdEntidad=:e AND UsuarioID=:u
            """),
                {
                    "e": id_actual(),
                    "u": usuario,
                    "d": _utc(m.desde),
                    "h": _utc(m.hasta),
                    "t": int(m.soporte),
                },
            )
            acceso_personal.evento(conn, usuario, m.accion, m.accion == "Cambio")
            _finalizar(conn, usuario, solicitud, m.accion, autoria)
            return True
    except Exception:
        service._deshacer(deshacer)
        raise


_logger = logging.getLogger(__name__)
# La decisión congelada no puede aplicarse aunque cambie el entorno. No se reintenta.
_DEFINITIVOS = {
    "OBJETIVO_INVALIDO",
    "AUTOGESTION_NO_PERMITIDA",
    "VIGENCIA_AGOTADA",
    "SOLICITUD_DESACTUALIZADA",
    "CONTENIDO_ALTERADO",
    "DECISION_NO_DIRECTA",
    "USUARIO_NO_ENCONTRADO",
}
# Causas que se corrigen o son temporales. Se vuelven a intentar.
_MOTIVOS = _DEFINITIVOS | {
    "WORKOS_NO_DISPONIBLE",
    "WORKOS_RECHAZO",
    "ORGANIZACION_NO_AUTORIZADA",
    "SOLICITUD_NO_ENCONTRADA",
    "USUARIOS_OCUPADOS",
    "POLITICA_ROLES_NO_CONFIGURADA",
    "ROLES_DESINCRONIZADOS",
    "ROLES_INCOMPATIBLES",
    "NIVEL_INSUFICIENTE",
    "PERMISOS_INCOMPATIBLES",
    "SEGREGACION_NO_DISPONIBLE",
    "SEGREGACION_NO_CONFIGURADA",
    "ASIGNACIONES_INVALIDAS",
    "PRINCIPAL_NO_ASIGNADA",
    "MULTIAGENCIA_NO_PERMITIDA",
    "ULTIMO_ADMIN",
    "SIN_PERMISO",
    "ACTOR_NO_ACTIVO",
    "USUARIO_EN_CONCILIACION",
    "IDENTIDAD_NO_DISPONIBLE",
    "CAMBIO_NO_DISPONIBLE",
    "IDENTIDAD_EXISTENTE",
    "USUARIO_PENDIENTE_DE_VINCULO",
    "USUARIO_WORKOS_SIN_MEMBRESIA",
    "VINCULO_EN_CONFLICTO",
    "INVITACION_SIN_ROL",
}


def _motivo(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        codigo = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if codigo == "ASIGNACIONES_CAJA_OCUPADAS":
            return "ERROR_BLOQUEO_CAJA"
        if isinstance(codigo, str) and codigo in _MOTIVOS:
            return codigo
        return "OPERACION_RECHAZADA"
    return "ERROR_SQL" if isinstance(exc, SQLAlchemyError) else "DATOS_INVALIDOS"


def _fallo(
    motivo: str,
    solicitud: int | None,
    cantidad: int = 1,
    *,
    revocacion: bool = False,
    ejecutor: str = SUJETO_SISTEMA,
) -> None:
    campos = {
        "motivo": motivo,
        "solicitud": solicitud,
        "cantidad": cantidad,
        "definitivo": motivo in _DEFINITIVOS,
    }
    pendiente = motivo == "ASIGNACIONES_CAJA_OCUPADAS"
    log_evento(
        _logger,
        "SEG_DIRECTORIO",
        nivel=logging.WARNING if pendiente else logging.ERROR,
        entidad=id_actual(),
        resultado="PendienteReintento" if pendiente else "Fallido",
        **campos,
    )
    # La transacción del movimiento ya terminó. El fallo debe sobrevivir al rollback.
    audit.registrar(
        audit.EventoAuditoria(
            accion="SEG_DIRECTORIO",
            tabla="Seguridad.DirectorioPersonal"
            if not revocacion
            else "Seguridad.EventoPersonal",
            id_registro=str(solicitud) if solicitud is not None else None,
            resultado="Fallido",
            usuario=None,
            sujeto=ejecutor,
            ip=None,
            descripcion=motivo,
            cambios={**campos, "entidad": id_actual()},
            correlacion=trace_id(),
        )
    )


def _pendientes() -> list[int]:
    """Excluye los rechazos definitivos ya auditados. AplicadoUTC sigue en NULL.

    La bitácora encadenada es la constancia. Si no se pudo escribir, se reintenta.
    """
    with get_engine("seguridad").connect() as conn:
        return list(
            conn.scalars(
                text("""
            SELECT d.IdSolicitud FROM Seguridad.DirectorioPersonal d
            WHERE d.IdEntidad=:e AND d.AplicadoUTC IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM Auditoria.vw_Bitacora a
                WHERE a.TipoObjetivo='Seguridad.DirectorioPersonal'
                  AND a.IdObjetivo=CONVERT(varchar(100),d.IdSolicitud)
                  AND a.CodigoEvento='SEG_DIRECTORIO' AND a.Resultado='Fallido'
                  AND JSON_VALUE(a.Cambios,'$.definitivo')='true'
                  AND JSON_VALUE(a.Cambios,'$.entidad')=CONVERT(varchar(6),d.IdEntidad))
            ORDER BY d.IdSolicitud
        """),
                {"e": id_actual()},
            ).all()
        )


@dataclass
class ConteoDirectorio(Conteo):
    yaAplicados: int = 0
    pendientesReintento: int = 0


def _reconciliar(
    solicitud: int, ocupado: bool, conteo: ConteoDirectorio, ejecutor: str
) -> None:
    # Otra transacción, tras cerrar ambos contextos de _sincronizar.
    try:
        with get_engine("seguridad").connect() as conn:
            estado = conn.scalar(
                text("""
                SELECT CASE WHEN d.AplicadoUTC IS NOT NULL THEN 'Aplicado'
                            WHEN NOT EXISTS (
                                SELECT 1 FROM Auditoria.vw_Bitacora a
                                WHERE a.TipoObjetivo='Seguridad.DirectorioPersonal'
                                  AND a.IdObjetivo=CONVERT(varchar(100),d.IdSolicitud)
                                  AND a.CodigoEvento='SEG_DIRECTORIO' AND a.Resultado='Fallido'
                                  AND JSON_VALUE(a.Cambios,'$.definitivo')='true'
                                  AND JSON_VALUE(a.Cambios,'$.entidad')=CONVERT(varchar(6),d.IdEntidad)) THEN 'Pendiente'
                            ELSE 'Rechazado' END
                FROM Seguridad.DirectorioPersonal d
                WHERE d.IdEntidad=:e AND d.IdSolicitud=:s
            """),
                {"e": id_actual(), "s": solicitud},
            )
    except SQLAlchemyError:
        estado = None
    if estado == "Aplicado":
        conteo.yaAplicados += 1
        log_evento(
            _logger,
            "SEG_DIRECTORIO",
            entidad=id_actual(),
            solicitud=solicitud,
            resultado="YaAplicado",
        )
    elif ocupado and estado == "Pendiente":
        conteo.pendientesReintento += 1
        _fallo("ASIGNACIONES_CAJA_OCUPADAS", solicitud, ejecutor=ejecutor)
    else:
        conteo.errores += 1
        _fallo(
            "VERIFICACION_FALLIDA" if estado is None else "SOLICITUD_NO_DISPONIBLE",
            solicitud,
            ejecutor=ejecutor,
        )


@en_traza_vigente()
def sincronizar(ejecutor: str = SUJETO_SISTEMA) -> ConteoDirectorio:
    """`ejecutor`: KeyUsuario de quien la lanza a mano; la tarea actúa como `sys`."""
    try:
        ids = _pendientes()
    except Exception:
        _fallo("LECTURA_FALLIDA", None, ejecutor=ejecutor)
        raise
    conteo = ConteoDirectorio(procesados=len(ids))
    ocupadas: list[int] = []
    for solicitud in ids:
        try:
            aplicado = _sincronizar(solicitud, ejecutor)
        except CorteOcupado:
            ocupadas.append(solicitud)
        except (HTTPException, SQLAlchemyError, ValueError) as exc:
            conteo.errores += 1
            _fallo(_motivo(exc), solicitud, ejecutor=ejecutor)
        except Exception:
            _fallo("SINCRONIZACION_FALLIDA", solicitud, ejecutor=ejecutor)
            raise
        else:
            if aplicado:
                conteo.modificados += 1
                log_evento(
                    _logger,
                    "SEG_DIRECTORIO",
                    entidad=id_actual(),
                    solicitud=solicitud,
                    resultado="Exitoso",
                )
            else:
                _reconciliar(solicitud, False, conteo, ejecutor)
    try:
        pendientes = acceso_personal.despachar()
    except Exception:
        _fallo("DESPACHO_FALLIDO", None, revocacion=True, ejecutor=ejecutor)
        raise
    if pendientes:
        _fallo(
            "REVOCACION_PENDIENTE", None, pendientes, revocacion=True, ejecutor=ejecutor
        )
        conteo.errores += pendientes
    if ocupadas:
        # Una sola espera por lote, sin retener conexiones ni repetir efectos.
        sleep(1)
        for solicitud in ocupadas:
            _reconciliar(solicitud, True, conteo, ejecutor)
    return conteo
