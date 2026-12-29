"""SEG-032. Reserva de entrega serializada en la bitácora de SeguridadDB."""

import json
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any, Literal
from uuid import uuid4

from fastapi import Response
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security.audit import EventoAuditoria, registrar_en_transaccion
from app.core.security.auth import ROLES, Usuario
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.contratos import IdSolicitud
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan


class ExportacionPendiente(CamelModel):
    id_solicitud: IdSolicitud
    estado: Literal["Pendiente", "Aprobada"]
    requiere_aprobacion: Literal[True] = True


PENDIENTE: dict[str, Any] = {
    "description": "E0-08 en curso. Repetir la petición después de su ejecución.",
    "content": {
        "application/json": {
            "schema": ExportacionPendiente.model_json_schema(by_alias=True)
        }
    },
}


class Exportacion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        return Plan(contenido, {}, contenido, objetivo.id)

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return objetivo.id

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        # E0-08 deja la autorización en Ejecutada. La descarga la consume bajo bloqueo.
        if contenido["huella"] != objetivo.id:
            raise problema(409, "EXPORTACION_INVALIDA", "La exportación cambió.")


OPERACION = Operacion(
    "SEG-EXPORTAR",
    "Exportacion",
    "seguridad",
    frozenset(ROLES),
    "seg-exportar-aprobar",
    Exportacion(),
    solicitud_directa=False,
    evento_ejecucion="SEG_EXPORT_APROBADA",
)

_BLOQUEO = text("""
DECLARE @r int;
EXEC @r=sys.sp_getapplock @Resource=:clave,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=10000;
IF @r<0 THROW 58071,'No se pudo reservar la exportacion.',1;
""")
_ACUMULADO = text("""
SELECT COALESCE(SUM(CONVERT(bigint,JSON_VALUE(Cambios,'$.filas'))),0),
       CASE WHEN MAX(FechaHoraUTC)>DATEADD(second,-:pausa,SYSUTCDATETIME()) THEN 1 ELSE 0 END
FROM Auditoria.Auditoria
WHERE IdEntidad=:entidad AND UsuarioID=:actor AND CodigoEvento='SEG_EXPORT_ENTREGA'
AND FechaHoraUTC>=DATEADD(minute,-:minutos,SYSUTCDATETIME())
""")
_PERMISO = text("""
SELECT TOP(1) IdSolicitud,Estado FROM Seguridad.SolicitudAprobacion s
WHERE s.IdEntidad=:entidad AND IdOrganizacion=:org AND IdInternoSolicitante=:actor
AND SolicitadoPor=:sujeto AND CodigoTransaccion='SEG-EXPORTAR' AND IdObjetivo=:huella
AND (EnCurso=1 OR (Estado='Ejecutada' AND IdInternoResolutor<>:actor AND ResueltoPor<>:sujeto
AND ResueltoPor<>:sistema AND FechaResolucion>=DATEADD(minute,-30,SYSUTCDATETIME())
AND NOT EXISTS(SELECT 1 FROM Auditoria.Auditoria a WHERE a.IdEntidad=:entidad
AND a.UsuarioID=:actor AND a.CodigoEvento='SEG_EXPORT_ENTREGA'
AND a.FechaHoraUTC>=s.FechaResolucion AND JSON_VALUE(a.Cambios,'$.solicitud')=CONVERT(varchar(20),s.IdSolicitud))))
ORDER BY IdSolicitud DESC
""")


def _solicitar(usuario: Usuario, ip: str, huella: str, datos: dict[str, Any]) -> int:
    from app.modules.aprobaciones import router

    actor = router.actual(usuario)
    if (
        actor.id_interno != usuario.interno()
        or actor.sujeto != usuario.id_usuario
        or actor.organizacion != usuario.id_organizacion
    ):
        raise problema(403, "SIN_PERMISO", "La identidad cambió.")
    return router.servicio().solicitar(
        actor,
        OPERACION.codigo,
        Objetivo("Exportacion", huella, usuario.agencia()),
        datos,
        datetime.now(UTC).date(),
        ContextoAuditoria(usuario.id_sesion, ip, agencia_actor=usuario.agencia()),
    )


def controlar(
    usuario: Usuario, ip: str, recurso: str, formato: str, filas: int, datos: Any
) -> str | Response:
    """Devuelve una marca para volúmenes masivos o una respuesta sin archivo."""
    cfg = get_settings()
    actor = exigir_id_interno(usuario.interno())
    entidad = id_actual()
    params = {
        "actor": actor,
        "entidad": entidad,
        "minutos": cfg.exportacion_ventana_minutos,
        "pausa": cfg.exportacion_pausa_segundos,
    }
    marca = uuid4().hex
    solicitud = None
    with get_engine("seguridad").begin() as conn:
        conn.execute(_BLOQUEO, {"clave": f"seg-export:{entidad}:{actor}"})
        acumulado, rapida = conn.execute(_ACUMULADO, params).one()
        masiva = acumulado + filas >= cfg.exportacion_umbral
        if rapida and not masiva:
            raise problema(
                429, "EXPORTACION_FRECUENTE", "Espere antes de volver a exportar."
            )
        if masiva:
            cuerpo = json.dumps(
                [entidad, actor, usuario.agencia(), recurso, formato, filas, datos],
                sort_keys=True,
                default=str,
                separators=(",", ":"),
            )
            huella = sha256(cuerpo.encode()).hexdigest()[:60]
            previa = (
                conn.execute(
                    _PERMISO,
                    {
                        **params,
                        "org": usuario.id_organizacion,
                        "sistema": SUJETO_SISTEMA,
                        "sujeto": usuario.id_usuario,
                        "huella": huella,
                    },
                )
                .mappings()
                .first()
            )
            if previa is None:
                solicitud = _solicitar(
                    usuario,
                    ip,
                    huella,
                    {
                        "recurso": recurso,
                        "formato": formato,
                        "filas": filas,
                        "acumulado": acumulado,
                        "huella": huella,
                    },
                )
            else:
                solicitud = int(previa["IdSolicitud"])
            if previa is None or previa["Estado"] != "Ejecutada":
                return JSONResponse(
                    ExportacionPendiente(
                        id_solicitud=solicitud,
                        estado=previa["Estado"] if previa else "Pendiente",
                    ).model_dump(by_alias=True),
                    status_code=202,
                    headers={"Cache-Control": "no-store"},
                )
        registrar_en_transaccion(
            conn,
            EventoAuditoria(
                "SEG_EXPORT_ENTREGA",
                "Exportacion",
                marca,
                "Exitoso",
                actor,
                ip,
                f"{recurso} {formato} filas={filas}",
                roles=usuario.roles_texto(),
                sesion=usuario.id_sesion,
                cambios={
                    "filas": filas,
                    "solicitud": solicitud,
                    "acumulado": acumulado + filas,
                },
            ),
        )
    return marca if masiva else ""
