"""Lógica de negocio del monitor de tareas programadas (E8-08)."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security import audit, modulos
from app.core.security.auth import Usuario
from app.core.tareas import cadencia, ejecutor, registro
from app.core.tareas.catalogo import modulo_de
from app.core.tareas.ejecutor import Conteo, TareaEnCurso, TareaRechazada
from app.modules.sistema import repository as repo
from app.modules.sistema.schemas import (
    CambioEstadoResultado,
    CambioHorarioEntrada,
    CambioHorarioResultado,
    EjecucionManualResultado,
    EjecucionTarea,
    PageEjecucionesTarea,
    TareaEstado,
)

# Tareas cuyo apagado deja ciega la plataforma (integridad de bitácora, alertas, vigilancia).
TAREAS_CRITICAS = frozenset(
    {"AUD_VERIFICAR_INTEGRIDAD", "AUD_EVALUAR_ALERTAS", "SIS_VIGILANTE"}
)


def _a_utc(valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    return valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor


def _a_ejecucion(fila: Mapping[str, Any]) -> EjecucionTarea:
    inicio_crudo = (
        fila.get("InicioUTC") or fila.get("FechaInicioUTC") or fila.get("FechaUTC")
    )
    inicio = _a_utc(inicio_crudo) if isinstance(inicio_crudo, datetime) else None
    fin_crudo = fila.get("FinUTC")
    fin = _a_utc(fin_crudo) if isinstance(fin_crudo, datetime) else None
    duracion_ms: int | None = None
    if inicio is not None and fin is not None:
        duracion_ms = max(int((fin - inicio).total_seconds() * 1000), 0)
    return EjecucionTarea(
        id_ejecucion=int(fila["IdEjecucion"]),
        codigo=str(fila["Codigo"]),
        inicio_utc=inicio,
        fin_utc=fin,
        resultado=fila.get("Resultado"),
        procesados=int(fila.get("Procesados") or 0),
        modificados=int(fila.get("Modificados") or 0),
        codigo_error=fila.get("CodigoError"),
        ejecutada_por=fila.get("EjecutadaPor"),
        motivo=fila.get("Motivo"),
        duracion_ms=duracion_ms,
    )


def _prioridad_estado(tarea: TareaEstado) -> tuple[int, str, str]:
    ultima = tarea.ultima_ejecucion
    if ultima is not None and ultima.resultado == "Fallido":
        grupo = 0
    elif ultima is not None and ultima.resultado == "Parcial":
        grupo = 1
    elif tarea.en_curso:
        grupo = 2
    else:
        grupo = 3
    return (grupo, tarea.modulo, tarea.codigo)


def listar_tareas(conn: Connection) -> list[TareaEstado]:
    """Lista las tareas programadas con su última ejecución, fallidas primero."""
    tareas = repo.listar_tareas(conn)
    ultimas = {
        str(fila["Codigo"]): _a_ejecucion(fila)
        for fila in repo.ultimas_ejecuciones(conn)
    }
    resultado: list[TareaEstado] = []
    for fila in tareas:
        codigo = str(fila["Codigo"])
        ultima = ultimas.get(codigo)
        en_curso = (
            ultima is not None and ultima.fin_utc is None and ultima.resultado is None
        )
        base = registro.CADENCIAS.get(codigo)
        vigente = (
            None
            if base is None
            else cadencia.con_horario(
                base, fila.get("HorarioIntervaloSeg"), fila.get("HorarioHora")
            )
        )
        resultado.append(
            TareaEstado(
                codigo=codigo,
                descripcion=str(fila.get("Descripcion") or ""),
                modulo=str(fila.get("Modulo") or ""),
                programacion=str(fila.get("Programacion") or ""),
                estado=str(fila.get("Estado") or ""),
                permite_manual=bool(fila.get("PermiteManual")),
                ventana_esperada_min=(
                    None
                    if fila.get("VentanaEsperadaMin") is None
                    else int(fila["VentanaEsperadaMin"])
                ),
                en_curso=en_curso,
                ultima_ejecucion=ultima,
                tipo_horario=(
                    None
                    if vigente is None
                    else "intervalo"
                    if vigente.segundos is not None
                    else "anual"
                    if vigente.mes is not None
                    else "diaria"
                ),
                hora=None if vigente is None else vigente.hora,
                intervalo_segundos=None if vigente is None else vigente.segundos,
            )
        )
    resultado.sort(key=_prioridad_estado)
    return resultado


def historial_ejecuciones(
    conn: Connection, codigo: str, page: int, page_size: int
) -> PageEjecucionesTarea:
    """Historial paginado de ejecuciones de una tarea."""
    if repo.obtener_tarea(conn, codigo) is None:
        raise problema(404, "TAREA_NO_EXISTE", "La tarea programada no existe.")
    filas, total = repo.listar_ejecuciones(conn, codigo, page, page_size)
    return PageEjecucionesTarea(
        items=[_a_ejecucion(f) for f in filas],
        total=total,
        page=page,
        page_size=page_size,
    )


def _ejecutar_en_aprobaciones(
    codigo: str, por: str, motivo: str, usuario: Usuario
) -> Conteo:
    from app.integrations.workos_client import get_organizacion_id
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.motores import motor
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.aprobaciones.tareas import ejecutar as ejecutar_aprobaciones

    org = usuario.id_organizacion or get_organizacion_id()
    servicio = Servicio(motor("seguridad"), motor("cooperativa"), registro_inicial())
    try:
        res = ejecutar_aprobaciones(servicio, org, codigo, por, motivo)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if code == "TAREA_EN_EJECUCION":
            raise problema(
                409, "TAREA_EN_CURSO", "La tarea ya se encuentra en ejecución."
            ) from None
        if code == "TAREA_NO_DISPONIBLE":
            raise problema(
                409,
                "TAREA_NO_MANUAL",
                "La tarea no admite ejecución manual o no está habilitada.",
            ) from None
        raise
    return Conteo(res.procesados, res.modificados, res.errores)


def _auditar_manual(
    *,
    codigo: str,
    motivo: str,
    usuario: Usuario,
    ip: str,
    resultado: Literal["Exitoso", "Fallido"],
    id_ejecucion: int | None,
    conteo: Conteo,
) -> None:
    audit.registrar(
        audit.EventoAuditoria(
            accion="SIS_TAREA_MANUAL",
            tabla="Sistema.TareaEjecucion",
            id_registro=str(id_ejecucion) if id_ejecucion is not None else codigo,
            resultado=resultado,
            usuario=usuario.interno(),
            ip=ip,
            descripcion=(
                f"tarea={codigo} procesados={conteo.procesados}"
                f" modificados={conteo.modificados}"
            ),
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={
                "codigo": codigo,
                "motivo": motivo,
                "procesados": conteo.procesados,
                "modificados": conteo.modificados,
                "errores": conteo.errores,
            },
        )
    )


def ejecutar_manual(
    conn: Connection,
    codigo: str,
    motivo: str,
    usuario: Usuario,
    ip: str,
) -> EjecucionManualResultado:
    """Ejecuta manualmente una tarea usando el ejecutor existente (bloqueo y registro)."""
    tarea_db = repo.obtener_tarea(conn, codigo)
    if tarea_db is None or (
        codigo not in registro.TAREAS and codigo not in registro.APROBACIONES
    ):
        raise problema(404, "TAREA_NO_EXISTE", "La tarea programada no existe.")
    if modulo := modulo_de(codigo):
        modulos.exigir(modulo)
    if not bool(tarea_db.get("PermiteManual")) or tarea_db.get("Estado") != "A":
        raise problema(
            409,
            "TAREA_NO_MANUAL",
            "La tarea no admite ejecución manual o no está habilitada.",
        )

    motivo_limpio = motivo.strip()
    por = usuario.id_usuario
    try:
        if codigo in registro.APROBACIONES:
            conteo = _ejecutar_en_aprobaciones(codigo, por, motivo_limpio, usuario)
        else:
            try:
                conteo = ejecutor.ejecutar(
                    registro.TAREAS[codigo], por=por, motivo=motivo_limpio
                )
            except TareaEnCurso:
                raise problema(
                    409, "TAREA_EN_CURSO", "La tarea ya se encuentra en ejecución."
                ) from None
            except TareaRechazada as exc:
                raise problema(409, "TAREA_NO_MANUAL", str(exc)) from None
    except HTTPException:
        raise
    except Exception:
        ultima_fallida = repo.ultima_ejecucion(conn, codigo)
        _auditar_manual(
            codigo=codigo,
            motivo=motivo_limpio,
            usuario=usuario,
            ip=ip,
            resultado="Fallido",
            id_ejecucion=(
                int(ultima_fallida["IdEjecucion"])
                if ultima_fallida is not None
                else None
            ),
            conteo=Conteo(),
        )
        raise

    ultima = repo.ultima_ejecucion(conn, codigo)
    ejecucion = _a_ejecucion(ultima) if ultima is not None else None
    _auditar_manual(
        codigo=codigo,
        motivo=motivo_limpio,
        usuario=usuario,
        ip=ip,
        resultado="Exitoso",
        id_ejecucion=ejecucion.id_ejecucion if ejecucion is not None else None,
        conteo=conteo,
    )
    resultado = "Parcial" if conteo.errores else "Exitoso"
    return EjecucionManualResultado(
        codigo=codigo,
        resultado=resultado,
        procesados=conteo.procesados,
        modificados=conteo.modificados,
        errores=conteo.errores,
        ejecucion=ejecucion,
    )


def cambiar_estado(
    conn: Connection,
    codigo: str,
    estado: Literal["A", "I"],
    motivo: str,
    confirmar_critica: bool,
    usuario: Usuario,
    ip: str,
) -> CambioEstadoResultado:
    """Activa (A) o desactiva (I) una tarea; solo cambia el estado en la entidad de la sesión."""
    tarea = repo.obtener_tarea(conn, codigo)
    if tarea is None:
        raise problema(404, "TAREA_NO_EXISTE", "La tarea programada no existe.")
    anterior = str(tarea.get("Estado"))
    if anterior not in ("A", "I") or anterior == estado:
        raise problema(
            409,
            "TAREA_ESTADO_SIN_CAMBIO",
            "La tarea ya se encuentra en el estado solicitado.",
        )
    critica = codigo in TAREAS_CRITICAS
    if estado == "I" and critica and not confirmar_critica:
        raise problema(
            409,
            "CONFIRMACION_REQUERIDA",
            "Es una tarea crítica de seguridad: confirme explícitamente su desactivación.",
        )
    if not repo.cambiar_estado(conn, codigo, anterior, estado):
        conn.rollback()
        raise problema(
            409, "TAREA_ESTADO_CONCURRENTE", "El estado de la tarea cambió; reintente."
        )
    conn.commit()
    audit.registrar(
        audit.EventoAuditoria(
            accion="SIS_TAREA_ESTADO",
            tabla="Sistema.Tarea",
            id_registro=codigo,
            resultado="Exitoso",
            usuario=usuario.interno(),
            ip=ip,
            descripcion=f"tarea={codigo} estado={anterior}->{estado} critica={critica}",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={
                "codigo": codigo,
                "motivo": motivo.strip(),
                "estadoAnterior": anterior,
                "estadoNuevo": estado,
                "critica": critica,
                "confirmada": confirmar_critica,
            },
        )
    )
    return CambioEstadoResultado(
        codigo=codigo, estado=estado, estado_anterior=anterior, critica=critica
    )


def cambiar_horario(
    conn: Connection,
    codigo: str,
    entrada: CambioHorarioEntrada,
    usuario: Usuario,
    ip: str,
) -> CambioHorarioResultado:
    """Guarda la hora o el intervalo de una tarea; el planificador lo toma en su ciclo."""
    tarea = repo.obtener_tarea(conn, codigo)
    if tarea is None:
        raise problema(404, "TAREA_NO_EXISTE", "La tarea programada no existe.")
    base = registro.CADENCIAS.get(codigo)
    if base is None:
        raise problema(
            409, "TAREA_SIN_HORARIO", "La tarea no la planifica esta aplicación."
        )
    if (base.segundos is not None) != (entrada.intervalo_segundos is not None):
        raise problema(
            400,
            "HORARIO_INVALIDO",
            "La tarea es periódica: indique intervaloSegundos."
            if base.segundos is not None
            else "La tarea es diaria o anual: indique hora.",
        )
    ventana = tarea.get("VentanaEsperadaMin")
    if (
        entrada.intervalo_segundos is not None
        and ventana is not None
        and entrada.intervalo_segundos > int(ventana) * 60
    ):
        raise problema(
            400,
            "HORARIO_INVALIDO",
            f"El intervalo no puede superar la ventana esperada ({int(ventana)} min).",
        )
    critica = codigo in TAREAS_CRITICAS
    if critica and not entrada.confirmar_critica:
        raise problema(
            409,
            "CONFIRMACION_REQUERIDA",
            "Es una tarea crítica de seguridad: confirme explícitamente el cambio.",
        )
    nueva = cadencia.con_horario(base, entrada.intervalo_segundos, entrada.hora)
    anterior = str(tarea.get("Programacion") or "")
    programacion = cadencia.descripcion(nueva)
    repo.cambiar_horario(
        conn, codigo, entrada.hora, entrada.intervalo_segundos, programacion
    )
    conn.commit()
    audit.registrar(
        audit.EventoAuditoria(
            accion="SIS_TAREA_HORARIO",
            tabla="Sistema.Tarea",
            id_registro=codigo,
            resultado="Exitoso",
            usuario=usuario.interno(),
            ip=ip,
            descripcion=f"tarea={codigo} horario={programacion} critica={critica}",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={
                "codigo": codigo,
                "motivo": entrada.motivo,
                "programacionAnterior": anterior,
                "programacionNueva": programacion,
                "critica": critica,
                "confirmada": entrada.confirmar_critica,
            },
        )
    )
    return CambioHorarioResultado(
        codigo=codigo,
        programacion=programacion,
        hora=entrada.hora,
        intervalo_segundos=entrada.intervalo_segundos,
        critica=critica,
    )
