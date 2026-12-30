"""SEG-032. Reserva de entrega serializada en la bitácora de SeguridadDB."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from hmac import compare_digest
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
from app.core.trazabilidad import trace_id
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import verificar
from app.modules.aprobaciones.contratos import IdSolicitud
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan


class ExportacionPendiente(CamelModel):
    id_solicitud: IdSolicitud
    estado: Literal["Pendiente", "Aprobada"]
    requiere_aprobacion: Literal[True] = True


PENDIENTE: dict[str, Any] = {
    "description": "E0-08 en curso. Para la bitácora recuperar por idSolicitud después de Ejecutada.",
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
        # La bandeja no necesita los identificadores de los eventos del corte.
        resumen = {k: v for k, v in contenido.items() if k != "corte"}
        return Plan(contenido, {}, resumen, objetivo.id)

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
        ContextoAuditoria(
            usuario.id_sesion, ip, trace_id(), agencia_actor=usuario.agencia()
        ),
    )


Entregar = Callable[[Connection, str], Response]


@dataclass(frozen=True)
class Archivo:
    datos: Any
    entregar: Entregar


class EstadoExportacion(CamelModel):
    id_solicitud: IdSolicitud
    estado: Literal[
        "disponible",
        "consumida",
        "vencida",
        "incompatible",
        "contenido_no_reproducible",
    ]
    vence_en: datetime | None = None


def _huella(
    usuario: Usuario, recurso: str, formato: str, filas: int, datos: Any
) -> str:
    cuerpo = json.dumps(
        [
            id_actual(),
            exigir_id_interno(usuario.interno()),
            usuario.agencia(),
            recurso,
            formato,
            filas,
            datos,
        ],
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return sha256(cuerpo.encode()).hexdigest()[:60]


def _reservar(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    recurso: str,
    formato: str,
    filas: int,
    acumulado: int,
    solicitud: int | None,
    entregar: Entregar | None,
) -> str | Response:
    marca = uuid4().hex
    etiqueta = marca if solicitud is not None else ""
    # El archivo y la auditoría funcional deben quedar listos antes del consumo.
    respuesta = entregar(conn, etiqueta) if entregar else None
    if (
        solicitud is not None
        and entregar is not None
        and not conn.scalar(
            text("""SELECT 1 FROM Seguridad.SolicitudAprobacion
          WHERE IdEntidad=:e AND IdSolicitud=:s AND Estado='Ejecutada'
          AND FechaResolucion>=DATEADD(minute,-30,SYSUTCDATETIME())"""),
            {"e": id_actual(), "s": solicitud},
        )
    ):
        raise problema(409, "EXPORTACION_VENCIDA", "La autorización venció.")
    registrar_en_transaccion(
        conn,
        EventoAuditoria(
            "SEG_EXPORT_ENTREGA",
            "Exportacion",
            marca,
            "Exitoso",
            exigir_id_interno(usuario.interno()),
            ip,
            f"{recurso} {formato} filas={filas}",
            roles=usuario.roles_texto(),
            sesion=usuario.id_sesion,
            agencia=usuario.agencia(),
            cambios={
                "filas": filas,
                "solicitud": solicitud,
                "acumulado": acumulado + filas,
            },
        ),
    )
    return respuesta if respuesta is not None else etiqueta


def _bloquear(conn: Connection, actor: int, entidad: int) -> None:
    conn.execute(_BLOQUEO, {"clave": f"seg-export:{entidad}:{actor}"})


def controlar(
    usuario: Usuario,
    ip: str,
    recurso: str,
    formato: str,
    filas: int,
    datos: Any,
    *,
    corte: dict[str, Any] | None = None,
    entregar: Entregar | None = None,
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
    solicitud = None
    with get_engine("seguridad").begin() as conn:
        _bloquear(conn, actor, entidad)
        acumulado, rapida = conn.execute(_ACUMULADO, params).one()
        masiva = acumulado + filas >= cfg.exportacion_umbral
        if rapida and not masiva:
            raise problema(
                429, "EXPORTACION_FRECUENTE", "Espere antes de volver a exportar."
            )
        if masiva:
            huella = _huella(usuario, recurso, formato, filas, datos)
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
                        **({"corte": corte} if corte is not None else {}),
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
            if corte is not None:
                # Reintento de la petición original con contenido todavía idéntico.
                estado, guardado = _leer(conn, usuario, solicitud, recurso)
                if estado.estado != "disponible" or guardado.get("huella") != huella:
                    raise problema(
                        409, "EXPORTACION_INCOMPATIBLE", "Revise la autorización."
                    )
        return _reservar(
            conn, usuario, ip, recurso, formato, filas, acumulado, solicitud, entregar
        )


_POR_ID = text("""
SELECT s.IdObjetivo,s.IdAgencia,s.Contenido,s.HashContenido,s.Estado,
 DATEADD(minute,30,s.FechaResolucion) Vence,
 CASE WHEN s.FechaResolucion<DATEADD(minute,-30,SYSUTCDATETIME()) THEN 1 ELSE 0 END Vencida,
 CASE WHEN s.IdInternoResolutor<>:actor AND s.ResueltoPor<>:sujeto AND s.ResueltoPor<>:sistema
 AND s.FechaResolucion<=SYSUTCDATETIME() THEN 1 ELSE 0 END Independiente,
 CASE WHEN EXISTS (SELECT 1 FROM Auditoria.Auditoria a WHERE a.IdEntidad=s.IdEntidad
 AND a.UsuarioID=:actor AND a.CodigoEvento='SEG_EXPORT_ENTREGA' AND a.FechaHoraUTC>=s.FechaResolucion
 AND JSON_VALUE(a.Cambios,'$.solicitud')=CONVERT(varchar(20),s.IdSolicitud)) THEN 1 ELSE 0 END Consumida
FROM Seguridad.SolicitudAprobacion s
WHERE s.IdEntidad=:entidad AND s.IdOrganizacion=:org AND s.IdInternoSolicitante=:actor
 AND s.SolicitadoPor=:sujeto AND s.IdSolicitud=:id AND s.CodigoTransaccion='SEG-EXPORTAR'
 AND s.TipoObjetivo='Exportacion'
""")


def _leer(
    conn: Connection, usuario: Usuario, solicitud: int, recurso: str
) -> tuple[EstadoExportacion, dict[str, Any]]:
    fila = (
        conn.execute(
            _POR_ID,
            {
                "entidad": id_actual(),
                "org": usuario.id_organizacion,
                "actor": exigir_id_interno(usuario.interno()),
                "sujeto": usuario.id_usuario,
                "sistema": SUJETO_SISTEMA,
                "id": solicitud,
            },
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(
            404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no está disponible."
        )
    estado = EstadoExportacion(id_solicitud=solicitud, estado="incompatible")
    if (
        fila["IdAgencia"] != usuario.agencia()
        or fila["Estado"] != "Ejecutada"
        or not fila["Independiente"]
    ):
        return estado, {}
    congelado = verificar(fila["Contenido"], bytes(fila["HashContenido"]))
    datos = congelado["cambio"]
    if (
        datos["recurso"] != recurso
        or datos["huella"] != fila["IdObjetivo"]
        or congelado["version"] != fila["IdObjetivo"]
    ):
        return estado, {}
    estado.vence_en = fila["Vence"].replace(tzinfo=UTC)
    if fila["Consumida"]:
        estado.estado = "consumida"
    elif fila["Vencida"]:
        estado.estado = "vencida"
    elif not datos.get("corte"):
        estado.estado = "contenido_no_reproducible"
    else:
        estado.estado = "disponible"
    return estado, datos


def recuperar(
    usuario: Usuario,
    ip: str,
    recurso: str,
    solicitud: int,
    reconstruir: Callable[[Connection, dict[str, Any], str], Archivo | None],
    *,
    descargar: bool,
) -> EstadoExportacion | Response:
    actor = exigir_id_interno(usuario.interno())
    entidad = id_actual()
    with get_engine("seguridad").begin() as conn:
        if descargar:
            _bloquear(conn, actor, entidad)
        estado, datos = _leer(conn, usuario, solicitud, recurso)
        if estado.estado == "disponible":
            archivo = reconstruir(conn, datos["corte"], datos["formato"])
            if archivo is None or not compare_digest(
                datos["huella"],
                _huella(
                    usuario, recurso, datos["formato"], datos["filas"], archivo.datos
                ),
            ):
                estado.estado = "contenido_no_reproducible"
            elif descargar:
                acumulado, _ = conn.execute(
                    _ACUMULADO,
                    {
                        "actor": actor,
                        "entidad": entidad,
                        "minutos": get_settings().exportacion_ventana_minutos,
                        "pausa": get_settings().exportacion_pausa_segundos,
                    },
                ).one()
                respuesta = _reservar(
                    conn,
                    usuario,
                    ip,
                    recurso,
                    datos["formato"],
                    datos["filas"],
                    acumulado,
                    solicitud,
                    archivo.entregar,
                )
                if isinstance(respuesta, Response):
                    return respuesta
                raise RuntimeError("No se generó la descarga")
        if descargar:
            raise problema(
                409,
                "EXPORTACION_" + estado.estado.upper(),
                "La autorización no permite descargar este archivo.",
            )
        return estado
