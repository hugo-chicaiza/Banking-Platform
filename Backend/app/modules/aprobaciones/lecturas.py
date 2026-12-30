"""Bandejas paginadas con alcance aplicado en SQL, nunca solo en el navegador."""

import calendar
import json
import statistics
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Connection, bindparam

from app.core.api.errors import problema
from app.core.csv.exportacion import enmascarar_documento
from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario
from app.modules.aprobaciones.congelacion import verificar
from app.modules.aprobaciones.contratos import (
    Bandeja,
    EstadoSolicitud,
    EventoSolicitud,
    HistorialAprobaciones,
    HistorialItem,
    IndicadoresAprobacion,
    IndicadorOperacion,
    PersonaSolicitada,
    Responsable,
    SolicitudDetalle,
    SolicitudResumen,
)
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import DIRECTORIO, Operacion
from app.modules.aprobaciones.repositorio import consulta, obtener
from app.modules.aprobaciones.servicio import Delegacion, Servicio, delegable
from app.modules.auth import agencias as contexto_agencias
from app.modules.parametros import general


def puede_ver_corte(usuario: Usuario) -> bool:
    agencia = usuario.agencia()
    if agencia is None:
        return False
    try:
        return contexto_agencias.es_matriz_activa(agencia)
    except HTTPException as error:
        if error.status_code != 503:
            raise
        # Una caída del verificador de Matriz oculta E2-01 y permite leer el resto.
        return False


def _fecha(valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    return valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor


def puede_decidir(
    servicio: Servicio,
    actor: Actor,
    operacion: Operacion,
    fila: dict[str, Any],
    delegaciones: list[Delegacion] | None = None,
) -> bool:
    """Acceso propio o por un encargo vigente."""
    if not operacion.permite_intervenir(actor, fila.get("IdObjetivo")):
        return False
    if operacion.permite_aprobar(actor):
        return True
    if delegaciones is None:
        delegaciones = servicio.delegaciones(actor, tolerante=True)
    return servicio.delegacion_para(delegaciones, actor, operacion, fila) is not None


_DELEGADAS = consulta("""SELECT IdSolicitud,CodigoTransaccion,TipoObjetivo,IdAgencia,
        SolicitadoPor,IdInternoSolicitante FROM Seguridad.SolicitudAprobacion
    WHERE IdOrganizacion=:org AND Estado='Pendiente' AND CodigoTransaccion IN :codigos
      AND SolicitadoPor<>:actor""").bindparams(bindparam("codigos", expanding=True))


def _delegadas(servicio: Servicio, actor: Actor, delegaciones: list[Delegacion]) -> str:
    """Pendientes ajenas que el actor puede decidir por un encargo (lista JSON).
    Con la misma regla que aplica la decisión."""
    codigos = sorted(
        {
            o.codigo
            for o in servicio.registro.operaciones()
            if delegable(o)
            and any(o.permite_aprobar(d.delegante) for d in delegaciones)
        }
    )
    if not codigos:
        return "[]"
    with servicio.seguridad.connect() as seg:
        filas = (
            seg.execute(
                _DELEGADAS,
                {
                    "org": actor.organizacion,
                    "codigos": codigos,
                    "actor": actor.sujeto,
                },
            )
            .mappings()
            .all()
        )
    ids = []
    for fila in filas:
        operacion = servicio.registro.buscar(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
        if operacion is not None and servicio.delegacion_para(
            delegaciones, actor, operacion, dict(fila)
        ):
            ids.append(fila["IdSolicitud"])
    return json.dumps(sorted(ids))


def resumen(
    servicio: Servicio,
    actor: Actor,
    fila: dict[str, Any],
    delegaciones: list[Delegacion] | None = None,
    *,
    contenido_verificado: dict[str, Any] | None = None,
) -> SolicitudResumen:
    try:
        operacion = servicio.registro.obtener(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
    except HTTPException as error:
        if error.status_code != 404:
            raise
        operacion = None
    ajena = fila["SolicitadoPor"] != actor.sujeto
    otro_aprobador = ajena and (
        operacion is None
        or not operacion.requiere_permiso_y_rol_aprobacion
        or fila["IdInternoSolicitante"] != actor.id_interno
    )
    pendiente = fila["Estado"] == "Pendiente"
    # Una sola vez: en los catálogos comunes consulta SeguridadDB
    puede_resolver = (
        pendiente
        and otro_aprobador
        and operacion is not None
        and puede_decidir(servicio, actor, operacion, fila, delegaciones)
    )
    # Para decidir un alta hay que saber de quién es; los demás no reciben sus datos
    ve_persona = fila["TipoObjetivo"] == "AltaUsuario" and (
        not ajena
        or puede_resolver
        or fila.get("ResueltoPor") == actor.sujeto
        or (operacion is not None and operacion.permite_aprobar(actor))
    )
    aprobable = puede_resolver
    persona = _persona(fila) if ve_persona else None
    if operacion and operacion.comparacion_completa and puede_resolver:
        congelado = contenido_verificado or verificar(
            fila["Contenido"], bytes(fila["HashContenido"])
        )
        aprobable = operacion.comparacion_completa(congelado)
        if (
            aprobable
            and contenido_verificado is not None
            and operacion.codigo == DIRECTORIO
            and congelado["cambio"]["accion"] == "Alta"
        ):
            persona = _datos_persona(congelado["cambio"]["alta"])
    return SolicitudResumen(
        persona=persona,
        id_solicitud=fila["IdSolicitud"],
        codigo_transaccion=fila["CodigoTransaccion"],
        tipo_objetivo=fila["TipoObjetivo"],
        id_objetivo=fila["IdObjetivo"],
        id_agencia=fila["IdAgencia"],
        estado=fila["Estado"],
        fecha_solicitud=fila["FechaSolicitud"].replace(tzinfo=UTC),
        solicitante=Responsable(
            sujeto=fila["SolicitadoPor"],
            nombre=fila["NombreSolicitante"],
            id_interno=fila["IdInternoSolicitante"],
        ),
        resolutor=Responsable(
            sujeto=fila["ResueltoPor"],
            nombre=fila["NombreResolutor"],
            id_interno=fila["IdInternoResolutor"],
        )
        if fila["ResueltoPor"]
        else None,
        fecha_resolucion=_fecha(fila["FechaResolucion"]),
        comentario=fila["Comentario"],
        codigo_error=fila["CodigoError"],
        puede_aprobar=aprobable,
        puede_rechazar=puede_resolver,
        puede_cancelar=pendiente
        and not ajena
        and (operacion is None or operacion.cancelable_por_solicitante),
        id_encargo=fila.get("IdEncargo"),
    )


def _persona(fila: dict[str, Any]) -> PersonaSolicitada:
    datos = verificar(fila["Contenido"], bytes(fila["HashContenido"]))["cambio"]
    return _datos_persona(datos)


def _datos_persona(datos: dict[str, Any]) -> PersonaSolicitada:
    return PersonaSolicitada(
        nombre=f"{datos['nombres']} {datos['apellidos']}",
        username=datos["username"],
        email=datos["email"],
        identificacion=enmascarar_documento(datos["cedula"]),
    )


def listar(
    servicio: Servicio,
    actor: Actor,
    bandeja: Literal["pendientes", "mias", "resueltas", "aprobadas"],
    page: int,
    page_size: int,
    agencia: str | None = None,
    estado: str | None = None,
    *,
    ver_corte: bool = False,
    delegaciones: list[Delegacion] | None = None,
) -> Bandeja:
    codigos = [
        o.codigo for o in servicio.registro.operaciones() if o.permite_aprobar(actor)
    ]
    supervisa_corte = ver_corte and "ADMIN" in actor.roles
    codigos_visibles = codigos
    if (
        supervisa_corte
        and bandeja in ("aprobadas", "resueltas")
        and "CON-CORTE-E201" not in codigos
    ):
        codigos_visibles = [*codigos, "CON-CORTE-E201"]
    sql = consulta("""SELECT *,COUNT(*) OVER() AS TotalFiltrado FROM Seguridad.SolicitudAprobacion
        WHERE IdOrganizacion=:org
        AND (:ver_corte=1 OR CodigoTransaccion<>'CON-CORTE-E201')
        AND (:global=1 OR IdAgencia IS NULL OR IdAgencia IN :agencias)
        AND (:agencia IS NULL OR IdAgencia IS NULL OR IdAgencia=:agencia)
        AND (SolicitadoPor=:actor OR CodigoTransaccion IN :codigos OR (:auditoria=1 AND :bandeja='resueltas')
          OR (:bandeja='resueltas' AND ResueltoPor=:actor)
          OR IdSolicitud IN (SELECT CONVERT(bigint,[value]) FROM OPENJSON(CAST(:delegadas AS nvarchar(max)))))
        AND ((:bandeja='mias' AND SolicitadoPor=:actor)
          OR (:bandeja='pendientes' AND Estado='Pendiente' AND SolicitadoPor<>:actor AND (CodigoTransaccion IN :codigos
            OR IdSolicitud IN (SELECT CONVERT(bigint,[value]) FROM OPENJSON(CAST(:delegadas AS nvarchar(max))))))
          OR (:bandeja='aprobadas' AND Estado='Aprobada' AND CodigoTransaccion='CON-CORTE-E201' AND CodigoTransaccion IN :codigos)
          OR (:bandeja='resueltas' AND Estado NOT IN('Pendiente','Aprobada')
            AND (CAST(:estado AS varchar(20)) IS NULL OR Estado=:estado)))
        ORDER BY FechaSolicitud DESC,IdSolicitud DESC OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY""").bindparams(
        bindparam("agencias", expanding=True), bindparam("codigos", expanding=True)
    )
    if delegaciones is None:
        delegaciones = servicio.delegaciones(actor, tolerante=True)
    args = {
        "delegadas": _delegadas(servicio, actor, delegaciones),
        "org": actor.organizacion,
        "global": int(actor.global_admin),
        "agencias": list(actor.agencias),
        "agencia": agencia,
        "auditoria": int("AUDITOR" in actor.roles or "org-exportar" in actor.permisos),
        "actor": actor.sujeto,
        "codigos": codigos_visibles,
        "bandeja": bandeja,
        "estado": estado,
        "ver_corte": int(ver_corte),
        "offset": (page - 1) * page_size,
        "limite": page_size,
    }
    with servicio.seguridad.connect() as seg:
        filas = seg.execute(sql, args).mappings().all()
        primera = (
            filas[0]
            if filas
            else (
                seg.execute(sql, {**args, "offset": 0, "limite": 1}).mappings().first()
                if page > 1
                else None
            )
        )
        pendientes = (
            seg.execute(
                sql,
                {
                    **args,
                    "bandeja": "pendientes",
                    "codigos": codigos,
                    "estado": None,
                    "offset": 0,
                    "limite": 1,
                },
            )
            .mappings()
            .first()
        )
    with servicio.cooperativa.connect() as coop:
        dias = general.valor(
            coop,
            "APR_DIAS_RESALTAR",
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
        )
    if not isinstance(dias, int) or isinstance(dias, bool):
        raise problema(
            503, "PARAMETRO_INVALIDO", "El umbral de antiguedad no es valido."
        )
    return Bandeja(
        items=[resumen(servicio, actor, dict(f), delegaciones) for f in filas],
        total=primera["TotalFiltrado"] if primera else 0,
        page=page,
        page_size=page_size,
        pendientes_para_mi=pendientes["TotalFiltrado"] if pendientes else 0,
        dias_resaltar=dias,
    )


def notificaciones(
    servicio: Servicio, actor: Actor, agencia: str | None, *, ver_corte: bool = False
) -> dict:
    """Avisos reales de la cola, con el mismo alcance de sus bandejas."""
    codigos = [
        o.codigo for o in servicio.registro.operaciones() if o.permite_aprobar(actor)
    ]
    sql = consulta("""SELECT TOP(50) *,COUNT(*) OVER() AS TotalFiltrado
        FROM Seguridad.SolicitudAprobacion
        WHERE IdOrganizacion=:org
          AND (:ver_corte=1 OR CodigoTransaccion<>'CON-CORTE-E201')
          AND (:global=1 OR IdAgencia IS NULL OR IdAgencia IN :agencias)
          AND (:agencia IS NULL OR IdAgencia IS NULL OR IdAgencia=:agencia)
          AND ((Estado='Pendiente' AND SolicitadoPor<>:actor AND (CodigoTransaccion IN :codigos
              OR IdSolicitud IN (SELECT CONVERT(bigint,[value]) FROM OPENJSON(CAST(:delegadas AS nvarchar(max))))))
            OR (SolicitadoPor=:actor AND Estado<>'Pendiente'))
        ORDER BY COALESCE(FechaResolucion,FechaSolicitud) DESC,IdSolicitud DESC""").bindparams(
        bindparam("agencias", expanding=True), bindparam("codigos", expanding=True)
    )
    delegaciones = servicio.delegaciones(actor, tolerante=True)
    delegadas = _delegadas(servicio, actor, delegaciones)
    with servicio.seguridad.connect() as seg:
        filas = (
            seg.execute(
                sql,
                {
                    "delegadas": delegadas,
                    "org": actor.organizacion,
                    "global": int(actor.global_admin),
                    "agencias": list(actor.agencias),
                    "agencia": agencia,
                    "actor": actor.sujeto,
                    "codigos": codigos,
                    "ver_corte": int(ver_corte),
                },
            )
            .mappings()
            .all()
        )
    return {
        "items": [
            resumen(servicio, actor, dict(f), delegaciones).model_dump(
                mode="json", by_alias=True
            )
            for f in filas
        ],
        "total": filas[0]["TotalFiltrado"] if filas else 0,
    }


def solicitud_global_por_objetivo(
    servicio: Servicio,
    actor: Actor,
    operacion: Operacion,
    id_objetivo: str,
    agencia: str | None = None,
) -> SolicitudResumen | None:
    actor.alcance(agencia)
    delegaciones = servicio.delegaciones(actor, tolerante=True)
    puede_revisar = operacion.permite_aprobar(actor) or (
        servicio.delegacion_para(
            delegaciones,
            actor,
            operacion,
            {
                "IdAgencia": agencia,
                "SolicitadoPor": None,
                "IdInternoSolicitante": None,
            },
        )
        is not None
    )
    with servicio.seguridad.connect() as seg:
        fila = (
            seg.execute(
                consulta("""
                SELECT TOP (1) * FROM Seguridad.SolicitudAprobacion
                WHERE IdOrganizacion=:org AND CodigoTransaccion=:codigo
                  AND TipoObjetivo=:tipo AND IdObjetivo=:objetivo
                  AND (IdAgencia=:agencia OR (IdAgencia IS NULL AND :agencia IS NULL))
                  AND (SolicitadoPor=:actor OR :puede_revisar=1)
                ORDER BY IdSolicitud DESC
            """),
                {
                    "org": actor.organizacion,
                    "codigo": operacion.codigo,
                    "tipo": operacion.tipo_objetivo,
                    "objetivo": id_objetivo,
                    "agencia": agencia,
                    "actor": actor.sujeto,
                    "puede_revisar": int(puede_revisar),
                },
            )
            .mappings()
            .first()
        )
    if fila is None:
        return None
    return resumen(servicio, actor, dict(fila), delegaciones)


def detalle(servicio: Servicio, actor: Actor, id_: int) -> SolicitudDetalle:
    delegaciones = None
    with servicio.seguridad.connect() as seg:
        fila = obtener(seg, id_, actor.organizacion)
        actor.alcance(fila["IdAgencia"])
        if fila["SolicitadoPor"] != actor.sujeto:
            try:
                operacion = servicio.registro.obtener(
                    fila["CodigoTransaccion"], fila["TipoObjetivo"]
                )
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                operacion = None
            if operacion is not None and not operacion.permite_aprobar(actor):
                delegaciones = servicio.delegaciones(actor, tolerante=True)
            autorizado = (
                bool(_ROLES_SUPERVISION & set(actor.roles))
                # Quien la resolvió (también un reemplazo) puede consultarla
                or fila.get("ResueltoPor") == actor.sujeto
                or (
                    operacion is not None
                    and puede_decidir(servicio, actor, operacion, fila, delegaciones)
                )
            )
        else:
            autorizado = True
        if not autorizado:
            raise problema(
                404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no esta disponible."
            )
        contenido = verificar(fila["Contenido"], bytes(fila["HashContenido"]))
        eventos = (
            seg.execute(
                consulta(
                    "SELECT * FROM Seguridad.SolicitudAprobacionEvento WHERE IdSolicitud=:id ORDER BY IdEvento"
                ),
                {"id": id_},
            )
            .mappings()
            .all()
        )
    delegante = None
    if fila.get("IdEncargo") is not None:
        delegante = _delegante(servicio, fila["IdEncargo"])
    return SolicitudDetalle(
        delegante=delegante,
        **resumen(
            servicio, actor, fila, delegaciones, contenido_verificado=contenido
        ).model_dump(),
        antes=contenido["antes"],
        despues=contenido["despues"],
        eventos=[
            EventoSolicitud(
                estado_anterior=e["EstadoAnterior"],
                estado_nuevo=e["EstadoNuevo"],
                responsable=Responsable(
                    sujeto=e["Sujeto"], nombre=e["Nombre"], id_interno=e["IdInterno"]
                )
                if e["Sujeto"]
                else None,
                comentario=e["Comentario"],
                fecha_evento=e["FechaEvento"].replace(tzinfo=UTC),
            )
            for e in eventos
        ],
    )


_DELEGANTE = consulta("""SELECT u.UsuarioID, u.KeyUsuario, u.Nombres, u.Apellidos
    FROM Organizacion.Encargo AS e
    JOIN Organizacion.Usuarios AS u
      ON u.IdEntidad=e.IdEntidad AND u.UsuarioID=e.IdDelegante
    WHERE e.IdEntidad=:entidad AND e.IdEncargo=:id""")


def _delegante(servicio: Servicio, id_encargo: int) -> Responsable | None:
    with servicio.seguridad.connect() as seg:
        fila = (
            seg.execute(_DELEGANTE, {"entidad": id_actual(), "id": id_encargo})
            .mappings()
            .first()
        )
    if fila is None:
        return None
    return Responsable(
        sujeto=fila["KeyUsuario"],
        nombre=f"{fila['Nombres'] or ''} {fila['Apellidos'] or ''}".strip() or None,
        id_interno=fila["UsuarioID"],
    )


_DESFASE_UTC = timedelta(hours=5)
MAX_DIAS_HISTORIAL = 366
_ROLES_SUPERVISION = frozenset({"ADMIN", "SUPERVISOR", "AUDITOR"})
_ESTADOS_APROBADOS = frozenset({"Aprobada", "Ejecutada", "Fallida"})

_WHERE_HISTORIAL = """
    FROM Seguridad.SolicitudAprobacion AS s
    WHERE s.IdOrganizacion = :org
      AND (:ver_corte=1 OR s.CodigoTransaccion<>'CON-CORTE-E201')
      AND (:global = 1 OR s.IdAgencia IS NULL OR s.IdAgencia IN :agencias)
      AND (:agencia IS NULL OR s.IdAgencia = :agencia)
      AND (CAST(:utc_desde AS datetime2) IS NULL OR s.FechaSolicitud >= :utc_desde)
      AND (CAST(:utc_hasta AS datetime2) IS NULL OR s.FechaSolicitud < :utc_hasta)
      AND (CAST(:estado AS varchar(20)) IS NULL OR s.Estado = :estado)
      AND (CAST(:operacion AS varchar(20)) IS NULL OR s.CodigoTransaccion = :operacion)
      AND (CAST(:solicitante AS int) IS NULL OR s.IdInternoSolicitante = :solicitante)
      AND (CAST(:aprobador AS int) IS NULL OR s.IdInternoResolutor = :aprobador)
"""

_SQL_HISTORIAL_PAGINA = consulta(
    "SELECT s.*, COUNT(*) OVER() AS TotalFiltrado"  # nosec B608 - SQL fijo parametrizado; _WHERE_HISTORIAL es constante
    + _WHERE_HISTORIAL
    + " ORDER BY s.FechaSolicitud DESC, s.IdSolicitud DESC"
    + " OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY"
).bindparams(bindparam("agencias", expanding=True))

_SQL_HISTORIAL_REPORTE = consulta(
    "SELECT s.*"  # nosec B608 - SQL fijo parametrizado; _WHERE_HISTORIAL es constante
    + _WHERE_HISTORIAL
    + " ORDER BY s.FechaSolicitud DESC, s.IdSolicitud DESC"
).bindparams(bindparam("agencias", expanding=True))

_SQL_INDICADORES = consulta(
    "SELECT s.CodigoTransaccion, s.Estado, s.FechaSolicitud, s.FechaResolucion,"  # nosec B608 - SQL fijo parametrizado; _WHERE_HISTORIAL es constante
    " CASE WHEN s.Estado IN ('Ejecutada', 'Fallida') AND (s.Intentos > 0"
    " OR EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacionEvento AS e"
    " WHERE e.IdSolicitud = s.IdSolicitud AND e.EstadoAnterior = 'Aprobada'"
    " AND e.EstadoNuevo IN ('Ejecutada', 'Fallida') AND e.Sujeto IS NULL))"
    " THEN 1 ELSE 0 END AS PorRelevo" + _WHERE_HISTORIAL
).bindparams(bindparam("agencias", expanding=True))


def dias_alerta(coop: Connection) -> int:
    dias = general.valor(
        coop,
        "APR_DIAS_RESALTAR",
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
    )
    if not isinstance(dias, int) or isinstance(dias, bool) or dias < 1:
        raise problema(
            503, "PARAMETRO_INVALIDO", "El umbral de antiguedad no es valido."
        )
    return dias


def _validar_rango_historial(
    desde: date | None,
    hasta: date | None,
    estado: EstadoSolicitud | str | None = None,
) -> tuple[date | None, date | None]:
    if estado == EstadoSolicitud.PENDIENTE and desde is None and hasta is None:
        return None, None
    if desde is None or hasta is None:
        raise problema(
            400, "RANGO_REQUERIDO", "Indique el rango de fechas (desde y hasta)."
        )
    if hasta < desde:
        raise problema(
            422, "RANGO_INVALIDO", "La fecha hasta no puede ser anterior a desde."
        )
    if (hasta - desde).days + 1 > MAX_DIAS_HISTORIAL:
        raise problema(
            422,
            "RANGO_EXCEDIDO",
            f"El rango no puede superar {MAX_DIAS_HISTORIAL} dias.",
        )
    return desde, hasta


def _validar_alcance_agencia(
    global_admin: bool, agencias: tuple[str, ...], agencia: str | None
) -> None:
    if agencia is not None and not global_admin and agencia not in agencias:
        raise problema(
            403,
            "AGENCIA_NO_AUTORIZADA",
            "No tiene acceso a las solicitudes de esa agencia.",
        )


def _params_historial(
    *,
    org: str,
    global_admin: bool,
    agencias: tuple[str, ...],
    desde: date | None,
    hasta: date | None,
    agencia: str | None = None,
    estado: EstadoSolicitud | str | None = None,
    operacion: str | None = None,
    solicitante: int | None = None,
    aprobador: int | None = None,
    ver_corte: bool = False,
) -> dict[str, Any]:
    utc_desde = (
        datetime.combine(desde, time()) + _DESFASE_UTC if desde is not None else None
    )
    utc_hasta = (
        datetime.combine(hasta + timedelta(days=1), time()) + _DESFASE_UTC
        if hasta is not None
        else None
    )
    return {
        "org": org,
        "global": int(global_admin),
        "agencias": list(agencias) or [""],
        "agencia": agencia,
        "utc_desde": utc_desde,
        "utc_hasta": utc_hasta,
        "estado": estado.value if isinstance(estado, EstadoSolicitud) else estado,
        "operacion": operacion,
        "solicitante": solicitante,
        "aprobador": aprobador,
        "ver_corte": int(ver_corte),
    }


def _resultado_ejecucion(fila: dict[str, Any]) -> str | None:
    if fila["Estado"] == "Ejecutada":
        return "Exitoso"
    if fila["Estado"] == "Fallida":
        return fila["CodigoError"] or "Fallida"
    return fila["CodigoError"]


def _item_historial(
    fila: dict[str, Any], umbral_alerta: int, ahora: datetime
) -> HistorialItem:
    fecha_sol = _fecha(fila["FechaSolicitud"])
    if fecha_sol is None:
        raise ValueError("FechaSolicitud requerida")
    fecha_res = _fecha(fila["FechaResolucion"])
    referencia = fecha_res or ahora
    antiguedad = max((referencia - fecha_sol).days, 0)
    vencida = fila["Estado"] == EstadoSolicitud.PENDIENTE and (
        ahora - fecha_sol
    ) > timedelta(days=umbral_alerta)
    return HistorialItem(
        id_solicitud=fila["IdSolicitud"],
        codigo_transaccion=fila["CodigoTransaccion"],
        tipo_objetivo=fila["TipoObjetivo"],
        id_objetivo=fila["IdObjetivo"],
        id_agencia=fila["IdAgencia"],
        estado=EstadoSolicitud(fila["Estado"]),
        solicitante=Responsable(
            sujeto=fila["SolicitadoPor"],
            nombre=fila["NombreSolicitante"],
            id_interno=fila["IdInternoSolicitante"],
        ),
        aprobador=Responsable(
            sujeto=fila["ResueltoPor"],
            nombre=fila["NombreResolutor"],
            id_interno=fila["IdInternoResolutor"],
        )
        if fila["ResueltoPor"]
        else None,
        fecha_solicitud=fecha_sol,
        fecha_resolucion=fecha_res,
        antiguedad_dias=antiguedad,
        vencida=vencida,
        resultado_ejecucion=_resultado_ejecucion(fila),
        comentario=fila["Comentario"],
        codigo_error=fila["CodigoError"],
    )


def historial(
    servicio: Servicio,
    actor: Actor,
    filtros: dict[str, Any],
    *,
    ahora: datetime | None = None,
    ver_corte: bool = False,
) -> HistorialAprobaciones:
    """Historial paginado de aprobaciones con antigüedad y alerta (E8-07)."""
    estado = filtros.get("estado")
    desde, hasta = _validar_rango_historial(
        filtros.get("desde"), filtros.get("hasta"), estado
    )
    agencia = filtros.get("agencia")
    _validar_alcance_agencia(actor.global_admin, actor.agencias, agencia)
    page: int = filtros["page"]
    page_size: int = filtros["page_size"]
    params = _params_historial(
        org=actor.organizacion,
        global_admin=actor.global_admin,
        agencias=actor.agencias,
        desde=desde,
        hasta=hasta,
        agencia=agencia,
        estado=estado,
        operacion=filtros.get("operacion"),
        solicitante=filtros.get("solicitante"),
        aprobador=filtros.get("aprobador"),
        ver_corte=ver_corte,
    )
    args = {**params, "offset": (page - 1) * page_size, "limite": page_size}
    with servicio.seguridad.connect() as seg:
        filas = seg.execute(_SQL_HISTORIAL_PAGINA, args).mappings().all()
        primera = (
            filas[0]
            if filas
            else (
                seg.execute(_SQL_HISTORIAL_PAGINA, {**args, "offset": 0, "limite": 1})
                .mappings()
                .first()
                if page > 1
                else None
            )
        )
    with servicio.cooperativa.connect() as coop:
        dias = dias_alerta(coop)
    instante = ahora or datetime.now(UTC)
    return HistorialAprobaciones(
        items=[_item_historial(dict(f), dias, instante) for f in filas],
        total=int(primera["TotalFiltrado"]) if primera else 0,
        page=page,
        page_size=page_size,
        dias_alerta=dias,
    )


def consultar_historial_reporte(
    seg: Connection,
    *,
    org: str,
    global_admin: bool,
    agencias: tuple[str, ...],
    desde: date,
    hasta: date,
    dias_alerta: int,
    agencia: str | None = None,
    estado: str | None = None,
    operacion: str | None = None,
    ahora: datetime | None = None,
    ver_corte: bool = False,
) -> list[HistorialItem]:
    """Reutiliza el mismo WHERE del historial para el reporte APR-01."""
    _validar_alcance_agencia(global_admin, agencias, agencia)
    params = _params_historial(
        org=org,
        global_admin=global_admin,
        agencias=agencias,
        desde=desde,
        hasta=hasta,
        agencia=agencia,
        estado=estado,
        operacion=operacion,
        ver_corte=ver_corte,
    )
    filas = seg.execute(_SQL_HISTORIAL_REPORTE, params).mappings().all()
    instante = ahora or datetime.now(UTC)
    return [_item_historial(dict(f), dias_alerta, instante) for f in filas]


def indicadores(
    servicio: Servicio,
    actor: Actor,
    anio: int,
    mes: int,
    agencia: str | None = None,
    *,
    ver_corte: bool = False,
) -> IndicadoresAprobacion:
    """Indicadores mensuales usando el mismo WHERE que el historial (E8-07)."""
    _validar_alcance_agencia(actor.global_admin, actor.agencias, agencia)
    desde = date(anio, mes, 1)
    hasta = date(anio, mes, calendar.monthrange(anio, mes)[1])
    params = _params_historial(
        org=actor.organizacion,
        global_admin=actor.global_admin,
        agencias=actor.agencias,
        desde=desde,
        hasta=hasta,
        agencia=agencia,
        ver_corte=ver_corte,
    )
    with servicio.seguridad.connect() as seg:
        filas = seg.execute(_SQL_INDICADORES, params).mappings().all()

    total = len(filas)
    por_op: dict[str, dict[str, int]] = {}
    aprobadas_tot = 0
    rechazadas_tot = 0
    relevo_tot = 0
    horas_resolucion: list[float] = []

    for f in filas:
        codigo = str(f["CodigoTransaccion"])
        estado = str(f["Estado"])
        grupo = por_op.setdefault(
            codigo,
            {
                "total": 0,
                "aprobadas": 0,
                "rechazadas": 0,
                "pendientes": 0,
                "canceladas": 0,
            },
        )
        grupo["total"] += 1
        if estado in _ESTADOS_APROBADOS:
            grupo["aprobadas"] += 1
            aprobadas_tot += 1
        elif estado == "Rechazada":
            grupo["rechazadas"] += 1
            rechazadas_tot += 1
        elif estado == "Pendiente":
            grupo["pendientes"] += 1
        elif estado == "Cancelada":
            grupo["canceladas"] += 1
        if f["PorRelevo"]:
            relevo_tot += 1
        fecha_sol = _fecha(f["FechaSolicitud"])
        fecha_res = _fecha(f["FechaResolucion"])
        if fecha_sol is not None and fecha_res is not None:
            duracion = (fecha_res - fecha_sol).total_seconds() / 3600.0
            horas_resolucion.append(max(duracion, 0.0))

    return IndicadoresAprobacion(
        anio=anio,
        mes=mes,
        agencia=agencia,
        total=total,
        por_operacion=[
            IndicadorOperacion(codigo_transaccion=codigo, **conteos)
            for codigo, conteos in sorted(por_op.items())
        ],
        porcentaje_aprobadas=round(aprobadas_tot * 100.0 / total, 2) if total else 0.0,
        porcentaje_rechazadas=round(rechazadas_tot * 100.0 / total, 2)
        if total
        else 0.0,
        mediana_resolucion_horas=(
            round(statistics.median(horas_resolucion), 2) if horas_resolucion else None
        ),
        resueltas_por_relevo=relevo_tot,
    )
