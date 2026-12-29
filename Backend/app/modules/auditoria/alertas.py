"""E8-09 · Alertas de seguridad sobre la bitacora de auditoria."""

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import (
    Connection,
    column,
    func,
    literal_column,
    select,
    text,
)
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.auditoria.schemas import (
    AlertaDetalle,
    AlertaItem,
    PageAlertas,
    ReglaAlertaEntrada,
    ReglaAlertaItem,
)
from app.modules.auditoria.service import _item as evento_item
from app.modules.notificaciones import eventos
from app.modules.notificaciones.modelos import DESFASE

CODIGO_OPERACION_REGLA = "AUD-REGLA-ALERTA"
TIPO_OBJETIVO_REGLA = "ReglaAlerta"

_USUARIO_DESC_RE = re.compile(r"\busuario=([A-Za-z0-9_.:-]+)")

_REGLAS_SELECT = """
    SELECT Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
           CantidadMinima, VentanaMinutos, AgruparPor, Estado, FechaActualizacionUTC
    FROM Auditoria.ReglaAlerta"""
_LISTAR_REGLAS = text(_REGLAS_SELECT + " ORDER BY Codigo")
_REGLAS_ACTIVAS = text(_REGLAS_SELECT + " WHERE Estado = 'A' ORDER BY Codigo")
_OBTENER_REGLA_BLOQUEO = text(
    """
    SELECT Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
           CantidadMinima, VentanaMinutos, AgruparPor, Estado, FechaActualizacionUTC
    FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK)
    WHERE Codigo = :codigo"""
)
_ACTUALIZAR_REGLA = text(
    """
    UPDATE Auditoria.ReglaAlerta
    SET CantidadMinima = :cantidad,
        VentanaMinutos = :ventana,
        AgruparPor = :agrupar_por,
        Estado = :estado,
        FechaActualizacionUTC = SYSUTCDATETIME()
    WHERE Codigo = :codigo"""
)
_EVENTOS_VENTANA = text(
    """
    SELECT a.AuditoriaID, a.UsuarioID, a.DireccionIP, a.IdAgencia, a.Descripcion
    FROM Auditoria.vw_Bitacora AS a
    WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = :codigo_evento
      AND a.FechaHoraUTC >= :inicio AND a.FechaHoraUTC < :fin
      AND (:resultado IS NULL OR a.Resultado = :resultado)
      AND (:texto IS NULL OR a.Descripcion LIKE '%' + :texto + '%')
    ORDER BY a.AuditoriaID ASC"""
)
_EXISTE_ALERTA = text(
    """
    SELECT IdAlerta
    FROM Auditoria.Alerta WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoRegla = :regla AND ValorGrupo = :grupo AND InicioVentanaUTC = :inicio"""
)
_INSERTAR_ALERTA = text(
    """
    INSERT Auditoria.Alerta (
        CodigoRegla, ValorGrupo, InicioVentanaUTC, FinVentanaUTC,
        PrimerEventoId, UltimoEventoId, CantidadEventos
    )
    OUTPUT inserted.IdAlerta
    VALUES (:regla, :grupo, :inicio, :fin, :primero, :ultimo, :cantidad)"""
)
_INSERTAR_ALERTA_EVENTO = text(
    """
    INSERT Auditoria.AlertaEvento (IdAlerta, AuditoriaID)
    VALUES (:id_alerta, :auditoria_id)"""
)

_ALERTA_SELECT = """
    SELECT a.IdAlerta, a.CodigoRegla, r.Nombre AS NombreRegla, a.ValorGrupo,
           a.InicioVentanaUTC, a.FinVentanaUTC, a.PrimerEventoId, a.UltimoEventoId,
           a.CantidadEventos, a.Estado, a.RevisadaPor,
           u.Nombres + ' ' + u.Apellidos AS NombreRevisor,
           a.NotaRevision, a.FechaCreacionUTC, a.FechaRevisionUTC
    FROM Auditoria.Alerta AS a
    JOIN Auditoria.ReglaAlerta AS r ON r.Codigo = a.CodigoRegla
    LEFT JOIN Organizacion.Usuarios AS u ON u.UsuarioID = a.RevisadaPor"""
_CONTAR_ALERTAS = text(
    "SELECT COUNT(*) FROM Auditoria.Alerta WHERE (:estado IS NULL OR Estado = :estado)"
)
_CONTAR_NUEVAS = text("SELECT COUNT(*) FROM Auditoria.Alerta WHERE Estado = 'Nueva'")
_LISTAR_ALERTAS = text(
    _ALERTA_SELECT
    + """
    WHERE (:estado IS NULL OR a.Estado = :estado)
    ORDER BY CASE WHEN a.Estado = 'Nueva' THEN 0 ELSE 1 END ASC,
             a.FechaCreacionUTC DESC, a.IdAlerta DESC
    OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY"""
)
_OBTENER_ALERTA = text(_ALERTA_SELECT + " WHERE a.IdAlerta = :id")
_OBTENER_ALERTA_BLOQUEO = text(
    "SELECT IdAlerta, Estado FROM Auditoria.Alerta WITH (UPDLOCK, HOLDLOCK) WHERE IdAlerta = :id"
)
_MARCAR_REVISADA = text(
    """
    UPDATE Auditoria.Alerta
    SET Estado = 'Revisada',
        RevisadaPor = :revisor,
        NotaRevision = :nota,
        FechaRevisionUTC = SYSUTCDATETIME()
    WHERE IdAlerta = :id AND Estado = 'Nueva'"""
)
_EVENTOS_DE_ALERTA = text(
    """
    SELECT a.AuditoriaID, a.IdEvento, COALESCE(a.CodigoEvento, a.NombreAccion) AS CodigoEvento,
           t.Modulo, t.Severidad, a.FechaHoraUTC, a.FechaHora, a.UsuarioID,
           u.Nombres + ' ' + u.Apellidos AS NombreUsuario, a.IdAgencia, a.Canal, a.DireccionIP,
           a.Resultado, COALESCE(a.TipoObjetivo, a.TablaAfectada) AS TipoObjetivo,
           COALESCE(a.IdObjetivo, a.IDRegistro) AS IdObjetivo, a.IdCorrelacion, a.Descripcion,
           a.FormatoAnterior
    FROM Auditoria.AlertaEvento AS ae
    JOIN Auditoria.vw_Bitacora AS a ON a.AuditoriaID = ae.AuditoriaID
    LEFT JOIN Auditoria.TipoEvento AS t ON t.CodigoEvento = COALESCE(a.CodigoEvento, a.NombreAccion)
    LEFT JOIN Organizacion.Usuarios AS u ON u.UsuarioID = a.UsuarioID
    WHERE ae.IdAlerta = :id
    ORDER BY a.AuditoriaID ASC"""
)


def _utc(valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    return valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor


def _a_regla(fila: Mapping[str, Any]) -> ReglaAlertaItem:
    fecha = _utc(fila["FechaActualizacionUTC"])
    if fecha is None:
        raise ValueError("FechaActualizacionUTC es obligatoria en ReglaAlerta.")
    return ReglaAlertaItem(
        codigo=str(fila["Codigo"]),
        nombre=str(fila["Nombre"]),
        descripcion=str(fila["Descripcion"]),
        codigo_evento=str(fila["CodigoEvento"]),
        filtro_resultado=fila["FiltroResultado"],
        filtro_texto=fila["FiltroTexto"],
        cantidad_minima=int(fila["CantidadMinima"]),
        ventana_minutos=int(fila["VentanaMinutos"]),
        agrupar_por=fila["AgruparPor"],
        estado=fila["Estado"],
        fecha_actualizacion_utc=fecha,
    )


def _a_alerta(fila: Mapping[str, Any]) -> AlertaItem:
    inicio = _utc(fila["InicioVentanaUTC"])
    fin = _utc(fila["FinVentanaUTC"])
    creacion = _utc(fila["FechaCreacionUTC"])
    if inicio is None or fin is None or creacion is None:
        raise ValueError("Las fechas de ventana y creacion son obligatorias en Alerta.")
    return AlertaItem(
        id_alerta=int(fila["IdAlerta"]),
        codigo_regla=str(fila["CodigoRegla"]),
        nombre_regla=fila.get("NombreRegla"),
        valor_grupo=str(fila["ValorGrupo"]),
        inicio_ventana_utc=inicio,
        fin_ventana_utc=fin,
        primer_evento_id=int(fila["PrimerEventoId"]),
        ultimo_evento_id=int(fila["UltimoEventoId"]),
        cantidad_eventos=int(fila["CantidadEventos"]),
        estado=fila["Estado"],
        revisada_por=(
            None if fila["RevisadaPor"] is None else int(fila["RevisadaPor"])
        ),
        nombre_revisor=fila.get("NombreRevisor"),
        nota_revision=fila["NotaRevision"],
        fecha_creacion_utc=creacion,
        fecha_revision_utc=_utc(fila["FechaRevisionUTC"]),
    )


def ventana_actual(
    ahora_utc: datetime, ventana_minutos: int
) -> tuple[datetime, datetime]:
    """Calcula la ventana fija alineada al reloj UTC para garantizar idempotencia."""
    base = (
        ahora_utc.replace(tzinfo=UTC)
        if ahora_utc.tzinfo is None
        else ahora_utc.astimezone(UTC)
    )
    ventana_seg = ventana_minutos * 60
    inicio_seg = (int(base.timestamp()) // ventana_seg) * ventana_seg
    inicio = datetime.fromtimestamp(inicio_seg, tz=UTC).replace(tzinfo=None)
    return inicio, inicio + timedelta(minutes=ventana_minutos)


def _valor_grupo(agrupar_por: str, evento: Mapping[str, Any]) -> str | None:
    if agrupar_por == "Ninguno":
        return "GLOBAL"
    if agrupar_por == "IP":
        ip = evento.get("DireccionIP")
        return str(ip).strip() if ip else None
    if agrupar_por == "Agencia":
        agencia = evento.get("IdAgencia")
        return str(agencia).strip() if agencia else None
    if agrupar_por == "Usuario":
        if evento.get("UsuarioID") is not None:
            return str(evento["UsuarioID"])
        match = _USUARIO_DESC_RE.search(str(evento.get("Descripcion") or ""))
        return match.group(1) if match else None
    return None


_ALERTAS_POR_AVISAR = text(
    """
    SELECT a.IdAlerta, r.Nombre
    FROM Auditoria.Alerta AS a
    JOIN Auditoria.ReglaAlerta AS r ON r.Codigo = a.CodigoRegla
    WHERE a.Estado = 'Nueva'
      AND a.FechaCreacionUTC >= DATEADD(hour, -24, SYSUTCDATETIME())
    ORDER BY a.IdAlerta"""
)
# Hechos sobre la cuenta de una persona: se le avisan también a ella. Las demás reglas
# (reversos, autoaprobación) vigilan lo que hizo el usuario y solo van al administrador.
_SOBRE_LA_CUENTA = {
    "LOGIN": "intentos fallidos de acceso a su cuenta",
    "ACCESO_DENEGADO": "solicitudes rechazadas hechas con su cuenta",
}
# TableClause y no table(): generar_aislamiento.py da permiso de escritura a lo declarado
# con table(), y aquí solo se lee.
_ALERTA = TableClause(
    "Alerta",
    column("IdAlerta"),
    column("CodigoRegla"),
    column("FechaCreacionUTC"),
    schema="Auditoria",
)
_REGLA = TableClause(
    "ReglaAlerta", column("Codigo"), column("CodigoEvento"), schema="Auditoria"
)
_ALERTA_EVENTO = TableClause(
    "AlertaEvento", column("IdAlerta"), column("AuditoriaID"), schema="Auditoria"
)
_BITACORA = TableClause(
    "vw_Bitacora",
    column("AuditoriaID"),
    column("UsuarioID"),
    column("Resultado"),
    column("FechaHoraUTC"),
    schema="Auditoria",
)
# Sin mirar si el administrador ya la revisó: a la persona se le avisa igual
_AFECTADOS = (
    select(
        _ALERTA.c.IdAlerta,
        _REGLA.c.CodigoEvento,
        _BITACORA.c.UsuarioID,
        func.count().label("Cantidad"),
        func.max(_BITACORA.c.FechaHoraUTC).label("Ultimo"),
    )
    .select_from(_ALERTA)
    .join(_REGLA, _REGLA.c.Codigo == _ALERTA.c.CodigoRegla)
    .join(_ALERTA_EVENTO, _ALERTA_EVENTO.c.IdAlerta == _ALERTA.c.IdAlerta)
    .join(_BITACORA, _BITACORA.c.AuditoriaID == _ALERTA_EVENTO.c.AuditoriaID)
    .where(
        _REGLA.c.CodigoEvento.in_(_SOBRE_LA_CUENTA),
        _BITACORA.c.Resultado == "Fallido",
        _BITACORA.c.UsuarioID.is_not(None),
        _ALERTA.c.FechaCreacionUTC
        >= func.dateadd(literal_column("hour"), -24, func.sysutcdatetime()),
    )
    .group_by(_ALERTA.c.IdAlerta, _REGLA.c.CodigoEvento, _BITACORA.c.UsuarioID)
    .order_by(_ALERTA.c.IdAlerta, _BITACORA.c.UsuarioID)
)
_USUARIOS_ACTIVOS = text(
    "SELECT UsuarioID, RolesWorkOS FROM Organizacion.Usuarios WHERE Estado = 'Activo'"
)


def evaluar_regla(
    conn: Connection, regla: Mapping[str, Any], ahora_utc: datetime
) -> tuple[int, int]:
    """Evalua una regla activa en la ventana actual. Devuelve (alertas_creadas, eventos)."""
    inicio, fin = ventana_actual(ahora_utc, int(regla["VentanaMinutos"]))
    eventos = (
        conn.execute(
            _EVENTOS_VENTANA,
            {
                "codigo_evento": regla["CodigoEvento"],
                "inicio": inicio,
                "fin": fin,
                "resultado": regla.get("FiltroResultado"),
                "texto": regla.get("FiltroTexto"),
            },
        )
        .mappings()
        .all()
    )
    grupos: dict[str, list[int]] = defaultdict(list)
    for evento in eventos:
        grupo = _valor_grupo(
            str(regla["AgruparPor"]), {str(k): v for k, v in evento.items()}
        )
        if grupo:
            grupos[grupo].append(int(evento["AuditoriaID"]))

    minimo = int(regla["CantidadMinima"])
    creadas = 0
    for grupo, ids in grupos.items():
        if len(ids) < minimo:
            continue
        existente = conn.execute(
            _EXISTE_ALERTA,
            {
                "regla": regla["Codigo"],
                "grupo": grupo[:100],
                "inicio": inicio,
            },
        ).scalar_one_or_none()
        if existente is not None:
            continue
        id_alerta = int(
            conn.execute(
                _INSERTAR_ALERTA,
                {
                    "regla": regla["Codigo"],
                    "grupo": grupo[:100],
                    "inicio": inicio,
                    "fin": fin,
                    "primero": min(ids),
                    "ultimo": max(ids),
                    "cantidad": len(ids),
                },
            ).scalar_one()
        )
        for id_evento in ids:
            conn.execute(
                _INSERTAR_ALERTA_EVENTO,
                {"id_alerta": id_alerta, "auditoria_id": id_evento},
            )
        creadas += 1
    return creadas, len(eventos)


def evaluar_alertas(conn: Connection, ahora_utc: datetime | None = None) -> Conteo:
    """Evalua todas las reglas activas y genera alertas de forma idempotente."""
    ahora = (ahora_utc or datetime.now(UTC)).replace(tzinfo=None)
    reglas = conn.execute(_REGLAS_ACTIVAS).mappings().all()
    creadas = 0
    for regla in reglas:
        nuevas, _ = evaluar_regla(conn, {str(k): v for k, v in regla.items()}, ahora)
        creadas += nuevas
    return Conteo(procesados=len(reglas), modificados=creadas)


def tarea_evaluar() -> Conteo:
    """Punto de entrada de la tarea programada AUD_EVALUAR_ALERTAS."""
    with get_engine("seguridad").begin() as conn:
        conteo = evaluar_alertas(conn)
    # Ya confirmadas: si avisar falla, la tarea queda con error y la siguiente completa
    _avisar_alertas()
    return conteo


def _avisar_alertas() -> None:
    """Un aviso por alerta reciente sin revisar y usuario ADMIN, el único rol que las ve, y
    otro a cada persona cuya cuenta la provocó (ASVS 6.3.5).
    Las dos bases no comparten transacción: se repasa en cada corrida."""
    with get_engine("seguridad").connect() as conn:
        alertas = conn.execute(_ALERTAS_POR_AVISAR).all()
        afectados = conn.execute(_AFECTADOS).all()
        if not alertas and not afectados:
            return
        administradores = [
            int(usuario)
            for usuario, roles in conn.execute(_USUARIOS_ACTIVOS)
            if "ADMIN" in {r.strip() for r in (roles or "").split(",")}
        ]
    with get_engine("cooperativa").begin() as conn:
        for id_alerta, regla in alertas:
            for usuario in administradores:
                eventos.alerta(conn, id_alerta, regla, usuario)
        for id_alerta, codigo, usuario, cantidad, ultimo in afectados:
            eventos.acceso_personal(
                conn,
                f"SOSPECHA:{id_alerta}:{usuario}",
                f"Se detectaron {_SOBRE_LA_CUENTA[codigo]}: {cantidad}. "
                f"Última vez: {ultimo - DESFASE:%d/%m/%Y a las %H:%M}.",
                int(usuario),
            )


def listar_alertas(
    conn: Connection, estado: str | None, page: int, page_size: int
) -> PageAlertas:
    """Lista alertas con nuevas primero y las mas recientes arriba."""
    total = int(conn.execute(_CONTAR_ALERTAS, {"estado": estado}).scalar_one())
    nuevas = int(conn.execute(_CONTAR_NUEVAS).scalar_one())
    filas = (
        conn.execute(
            _LISTAR_ALERTAS,
            {
                "estado": estado,
                "offset": (page - 1) * page_size,
                "page_size": page_size,
            },
        )
        .mappings()
        .all()
    )
    return PageAlertas(
        items=[_a_alerta({str(k): v for k, v in f.items()}) for f in filas],
        total=total,
        nuevas=nuevas,
        page=page,
        page_size=page_size,
    )


def detalle_alerta(conn: Connection, id_alerta: int) -> AlertaDetalle:
    """Obtiene el detalle de una alerta junto con los eventos relacionados."""
    fila = conn.execute(_OBTENER_ALERTA, {"id": id_alerta}).mappings().first()
    if fila is None:
        raise problema(404, "ALERTA_NO_ENCONTRADA", "La alerta de seguridad no existe.")
    eventos = conn.execute(_EVENTOS_DE_ALERTA, {"id": id_alerta}).mappings().all()
    return AlertaDetalle(
        **_a_alerta({str(k): v for k, v in fila.items()}).model_dump(),
        eventos=[evento_item({str(k): v for k, v in e.items()}) for e in eventos],
    )


def revisar_alerta(
    conn: Connection, id_alerta: int, id_usuario: int, nota: str
) -> AlertaItem:
    """Marca una alerta como Revisada con nota obligatoria."""
    actual = conn.execute(_OBTENER_ALERTA_BLOQUEO, {"id": id_alerta}).mappings().first()
    if actual is None:
        raise problema(404, "ALERTA_NO_ENCONTRADA", "La alerta de seguridad no existe.")
    if actual["Estado"] != "Nueva":
        raise problema(409, "ALERTA_YA_REVISADA", "La alerta ya fue revisada.")
    conn.execute(
        _MARCAR_REVISADA,
        {"id": id_alerta, "revisor": id_usuario, "nota": nota.strip()},
    )
    fila = conn.execute(_OBTENER_ALERTA, {"id": id_alerta}).mappings().first()
    if fila is None:
        raise problema(404, "ALERTA_NO_ENCONTRADA", "La alerta de seguridad no existe.")
    return _a_alerta({str(k): v for k, v in fila.items()})


def listar_reglas(conn: Connection) -> list[ReglaAlertaItem]:
    """Lista las reglas configuradas en Auditoria.ReglaAlerta."""
    return [
        _a_regla({str(k): v for k, v in f.items()})
        for f in conn.execute(_LISTAR_REGLAS).mappings().all()
    ]


def _version_regla(fila: Mapping[str, Any]) -> str:
    datos = {
        "cantidadMinima": int(fila["CantidadMinima"]),
        "ventanaMinutos": int(fila["VentanaMinutos"]),
        "agruparPor": str(fila["AgruparPor"]),
        "estado": str(fila["Estado"]),
    }
    return hashlib.sha256(json.dumps(datos, sort_keys=True).encode()).hexdigest()


class ReglaAlertaManejador:
    """Manejador de doble aprobacion para modificar una regla de alerta."""

    def _cargar(self, conn: Connection, codigo: str) -> dict[str, Any]:
        fila = (
            conn.execute(_OBTENER_REGLA_BLOQUEO, {"codigo": codigo}).mappings().first()
        )
        if fila is None:
            raise problema(
                404, "REGLA_ALERTA_NO_ENCONTRADA", "La regla de alerta no existe."
            )
        return {str(k): v for k, v in fila.items()}

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        del hoy
        try:
            datos = ReglaAlertaEntrada.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "Los parametros de la regla de alerta no son validos.",
            ) from None
        actual = self._cargar(conn, objetivo.id)
        antes = {
            "codigo": actual["Codigo"],
            "cantidadMinima": int(actual["CantidadMinima"]),
            "ventanaMinutos": int(actual["VentanaMinutos"]),
            "agruparPor": actual["AgruparPor"],
            "estado": actual["Estado"],
        }
        propuesto = datos.model_dump(mode="json", by_alias=True)
        return Plan(
            contenido=propuesto,
            antes=antes,
            despues={"codigo": actual["Codigo"], **propuesto},
            version=_version_regla(actual),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _version_regla(self._cargar(conn, objetivo.id))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        del solicitante, id_solicitud
        try:
            datos = ReglaAlertaEntrada.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "Los parametros de la regla de alerta no son validos.",
            ) from None
        self._cargar(conn, objetivo.id)
        conn.execute(
            _ACTUALIZAR_REGLA,
            {
                "codigo": objetivo.id,
                "cantidad": datos.cantidad_minima,
                "ventana": datos.ventana_minutos,
                "agrupar_por": datos.agrupar_por,
                "estado": datos.estado,
            },
        )


OPERACION_REGLA_ALERTA = Operacion(
    codigo=CODIGO_OPERACION_REGLA,
    tipo_objetivo=TIPO_OBJETIVO_REGLA,
    base="seguridad",
    roles_ejecucion=frozenset({"ADMIN"}),
    permiso_aprobacion="parametros:aprobar",
    manejador=ReglaAlertaManejador(),
    tabla_auditada="Auditoria.ReglaAlerta",
    evento_ejecucion="AUD_REGLA_ALERTA_ACTUALIZADA",
    solicitud_directa=False,
)
