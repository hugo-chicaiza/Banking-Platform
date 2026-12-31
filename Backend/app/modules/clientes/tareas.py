"""Seguimiento diario de vencimientos y mayoría de edad (E5-09)."""

from collections.abc import Callable
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.security import audit
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.tareas.ejecutor import Conteo, Tarea, TareaRechazada
from app.modules.clientes import repository
from app.modules.clientes.relaciones import edad_mayoria
from app.modules.notificaciones import eventos
from app.modules.parametros import general
from app.modules.parametros.service import hoy

Evento = Literal[
    "CLI_DOCUMENTO_VENCIDO",
    "CLI_RIESGO_POR_VENCER",
    "CLI_RIESGO_VENCIDO",
    "CLI_MAYORIA_EDAD",
]


def _registrar(
    conn: Connection,
    *,
    evento: Evento,
    id_cliente: int,
    referencia: int,
    fecha: date,
    motivo: str,
    suspender: bool = False,
) -> bool:
    nuevo = conn.execute(
        text("""
            INSERT Clientes.SeguimientoTarea (Evento, IdReferencia, FechaHito, IdCliente)
            OUTPUT inserted.IdCliente
            SELECT :evento, :referencia, :fecha, :cliente
            WHERE NOT EXISTS (
                SELECT 1 FROM Clientes.SeguimientoTarea WITH (UPDLOCK,HOLDLOCK)
                WHERE Evento=:evento AND IdReferencia=:referencia AND FechaHito=:fecha
            )
        """),
        {
            "evento": evento,
            "referencia": referencia,
            "fecha": fecha,
            "cliente": id_cliente,
        },
    ).scalar_one_or_none()
    # El hito puede existir desde que la ficha estaba pendiente. Si la ficha
    # se activó después con el mismo documento vencido, aún debe suspenderse.
    if nuevo is None and not suspender:
        return False
    if suspender:
        repository.actualizar_estado_cliente(conn, id_cliente, "Suspendido", motivo)
    anterior = "Activo" if suspender else None
    actual = "Suspendido" if suspender else None
    repository.insertar_historial_cliente(
        conn,
        id_cliente=id_cliente,
        tipo_operacion="U",
        campo="Estado" if suspender else "Seguimiento",
        modificado_por=0,
        # La tarea programada no tiene una IP de origen que auditar.
        direccion_ip="0.0.0.0",  # nosec B104
        observaciones=repository.observaciones_cambio(anterior, actual, motivo),
        valor_anterior=anterior,
        valor_nuevo=actual,
    )
    return True


def _documentos(conn: Connection, fecha: date) -> dict[Evento, Conteo]:
    evento: Evento = "CLI_DOCUMENTO_VENCIDO"
    conteo = Conteo()
    filas = conn.execute(
        text("""
        SELECT d.IdDocumento, d.IdCliente, d.FechaVencimiento, d.Principal,
               t.Nombre, t.AccionAlVencer, c.Estado
        FROM Clientes.Cliente c WITH (UPDLOCK,HOLDLOCK)
        JOIN Clientes.ClienteDocumento d WITH (HOLDLOCK) ON d.IdCliente=c.IdCliente
        JOIN Catalogo.TipoDocumentoIdentidad t ON t.Codigo=d.TipoDocumento
        WHERE d.Estado='REGISTRADO' AND d.FechaVencimiento<:fecha
          AND c.Estado NOT IN ('Eliminado','Cerrado')
        ORDER BY d.IdCliente,d.IdDocumento
    """),
        {"fecha": fecha},
    ).all()
    for fila in filas:
        suspender = bool(
            fila.Principal
            and fila.AccionAlVencer == "Suspender"
            and fila.Estado == "Activo"
        )
        motivo = f"{fila.Nombre} {'principal ' if fila.Principal else ''}vencido el {fila.FechaVencimiento:%d/%m/%Y}."
        conteo.procesados += 1
        nuevo = _registrar(
            conn,
            evento=evento,
            id_cliente=fila.IdCliente,
            referencia=fila.IdDocumento,
            fecha=fila.FechaVencimiento,
            motivo=motivo,
            suspender=suspender,
        )
        conteo.modificados += nuevo
        if nuevo:
            eventos.documento_vencido(
                conn, fila.IdCliente, fila.IdDocumento, fila.FechaVencimiento
            )
    return {evento: conteo}


def _riesgo(conn: Connection, fecha: date) -> dict[Evento, Conteo]:
    dias = general.valor(conn, "CLI_RIESGO_AVISO_DIAS", fecha)
    if type(dias) is not int or not 0 <= dias <= 365:
        raise TareaRechazada("CLI_RIESGO_AVISO_DIAS debe estar entre 0 y 365")
    conteos: dict[Evento, Conteo] = {
        "CLI_RIESGO_POR_VENCER": Conteo(),
        "CLI_RIESGO_VENCIDO": Conteo(),
    }
    filas = conn.execute(
        text("""
        SELECT r.IdEvaluacion, r.IdCliente, r.VigenteHasta
        FROM Clientes.RiesgoCliente r WITH (HOLDLOCK)
        JOIN Clientes.Cliente c ON c.IdCliente=r.IdCliente
        WHERE r.EsVigente=1 AND r.ResultadoEvaluacion='Aprobado'
          AND r.VigenteHasta<=:hasta AND c.Estado NOT IN ('Eliminado','Cerrado')
          AND ((r.EsPEP=0 AND r.NivelRiesgoLAFT<>'Alto') OR EXISTS (
            SELECT 1 FROM Seguridad.AprobacionAplicada a WITH (HOLDLOCK)
            WHERE a.IdSolicitud=r.IdSolicitud
              AND a.CodigoTransaccion IN ('CLI-RIESGO','CLI-REINCORPORAR')
          ))
    """),
        {"hasta": fecha + timedelta(days=dias)},
    ).all()
    for fila in filas:
        if fila.VigenteHasta < fecha:
            evento: Evento = "CLI_RIESGO_VENCIDO"
            motivo = f"Evaluación de riesgo vencida el {fila.VigenteHasta:%d/%m/%Y}."
        else:
            evento = "CLI_RIESGO_POR_VENCER"
            motivo = f"La evaluación de riesgo vence el {fila.VigenteHasta:%d/%m/%Y}."
        conteo = conteos[evento]
        conteo.procesados += 1
        conteo.modificados += _registrar(
            conn,
            evento=evento,
            id_cliente=fila.IdCliente,
            referencia=fila.IdEvaluacion,
            fecha=fila.VigenteHasta,
            motivo=motivo,
        )
    return conteos


def _mayoria(conn: Connection, fecha: date) -> dict[Evento, Conteo]:
    evento: Evento = "CLI_MAYORIA_EDAD"
    conteo = Conteo()
    filas = conn.execute(
        text("""
        SELECT c.IdCliente, hito.Fecha AS FechaMayoria
        FROM Clientes.Cliente c
        CROSS APPLY (SELECT DATEADD(year,:edad,c.FechaNacimiento) AS Aniversario) a
        CROSS APPLY (SELECT DATEADD(day,CASE WHEN MONTH(c.FechaNacimiento)=2
                  AND DAY(c.FechaNacimiento)=29 AND DAY(a.Aniversario)=28 THEN 1 ELSE 0 END,
                  a.Aniversario) AS Fecha) hito
        WHERE c.TipoCliente='Natural' AND c.Estado NOT IN ('Eliminado','Cerrado')
          AND hito.Fecha<=:fecha AND hito.Fecha>=CONVERT(date,
                    c.FechaRegistro AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time')
    """),
        {"fecha": fecha, "edad": edad_mayoria(conn, fecha)},
    ).all()
    for fila in filas:
        conteo.procesados += 1
        motivo = f"Cliente alcanzó la mayoría de edad el {fila.FechaMayoria:%d/%m/%Y}."
        if _revocar_tutor(conn, fila.IdCliente, fila.FechaMayoria):
            motivo += " Tutor revocado: revisar el subproducto de sus cuentas."
        conteo.modificados += _registrar(
            conn,
            evento=evento,
            id_cliente=fila.IdCliente,
            referencia=fila.IdCliente,
            fecha=fila.FechaMayoria,
            motivo=motivo,
        )
    return {evento: conteo}


def _revocar_tutor(conn: Connection, id_cliente: int, mayoria: date) -> bool:
    """CLI-I01: cierra la tutela de la minoría de edad y sus autorizaciones en cuentas.

    Se puede repetir: solo toca lo que sigue abierto. La cuenta conserva su subproducto.
    """
    valores = {
        "cliente": id_cliente,
        "mayoria": mayoria,
        "fin": mayoria - timedelta(days=1),
    }
    autorizaciones = conn.execute(
        text("""
            UPDATE a SET FechaFin=:fin, RevocadoEn=SYSUTCDATETIME()
            OUTPUT inserted.IdCuentaAutorizado
            FROM Cuentas.CuentaAutorizado AS a
            JOIN Cuentas.Cuenta AS c ON c.IdCuenta=a.IdCuenta
            WHERE c.IdCliente=:cliente AND a.Rol='Tutor' AND a.RevocadoEn IS NULL
              AND a.FechaInicio<=:fin
        """),
        valores,
    ).scalars()
    revocadas = list(autorizaciones)
    for id_autorizado in revocadas:
        eventos.autorizado(conn, id_cliente, id_autorizado, alta=False)
    tutelas = conn.execute(
        text("""
            UPDATE Clientes.ClienteRelacion
            SET FechaFin=:fin, FinalizadoPor=0, FinalizadoEn=SYSUTCDATETIME()
            WHERE IdCliente=:cliente AND TipoRelacion='Tutor' AND FechaInicio<=:fin
              AND (FechaFin IS NULL OR FechaFin>=:mayoria)
        """),
        valores,
    ).rowcount
    return bool(revocadas or tutelas)


def _ejecutar(tarea: Callable[[Connection, date], dict[Evento, Conteo]]) -> Conteo:
    with get_engine("cooperativa").begin() as conn:
        conteos = tarea(conn, hoy())
    for evento, conteo in conteos.items():
        if conteo.modificados:
            audit.registrar(
                audit.EventoAuditoria(
                    accion=evento,
                    tabla="Clientes.SeguimientoTarea",
                    id_registro=None,
                    resultado="Exitoso",
                    usuario=None,
                    ip=None,
                    descripcion=f"Registros de seguimiento: {conteo.modificados}",
                    sujeto=SUJETO_SISTEMA,
                )
            )
    return Conteo(
        procesados=sum(c.procesados for c in conteos.values()),
        modificados=sum(c.modificados for c in conteos.values()),
    )


TAREAS_CLIENTES = {
    "CLI_VENCER_DOCUMENTOS": Tarea(
        "CLI_VENCER_DOCUMENTOS", lambda: _ejecutar(_documentos)
    ),
    "CLI_RIESGO_POR_VENCER": Tarea("CLI_RIESGO_POR_VENCER", lambda: _ejecutar(_riesgo)),
    "CLI_MAYORIA_EDAD": Tarea("CLI_MAYORIA_EDAD", lambda: _ejecutar(_mayoria)),
}
