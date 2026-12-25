"""Selección a fecha y recuperación del devengo dentro del cierre diario."""

from collections.abc import Sequence
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import Connection, Row, bindparam, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.contabilidad import cierre_diario, repository
from app.modules.contabilidad.service import (
    ahora_ecuador,
    obtener_fecha_contable_actual,
)
from app.modules.creditos.cartera_devengo import retener_suspension_revision, transicion
from app.modules.creditos.devengo import BaseDevengo, contabilizar_dia
from app.modules.parametros.general import valor_vigente

CODIGO = "CRE_DEVENGO"
PARAMETRO = "CRE_INICIO_DEVENGO"


def _inicio(conn: Connection, fecha: date) -> date | None:
    try:
        _, dato = valor_vigente(conn, PARAMETRO, fecha)
    except HTTPException as error:
        if error.status_code == 404:
            return None
        raise
    try:
        inicio = date.fromisoformat(str(dato))
    except ValueError as error:
        raise problema(
            409, "DEVENGO_INICIO_INVALIDO", "Configure la fecha inicial del devengo."
        ) from error
    if str(dato) != inicio.isoformat() or inicio > fecha:
        raise problema(
            409, "DEVENGO_INICIO_INVALIDO", "La fecha inicial debe estar vigente."
        )
    return inicio


def cartera_al_corte(
    conn: Connection,
    fecha: date,
    *,
    incluir_sin_capital: bool = False,
    agencias: tuple[str, ...] | None = None,
):
    consulta = """
            WITH Pagos AS (
                SELECT p.IdCuota,SUM(p.Capital) AS Capital
                FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
                LEFT JOIN Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
                  ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago AND r.FechaReverso<=:fecha
                WHERE p.FechaPago<=:fecha AND r.IdCreditoCuotaPago IS NULL
                GROUP BY p.IdCuota
            )
            SELECT c.IdCredito,RTRIM(c.IdAgencia) AS Agencia,c.IdSubProducto,/*CONDICION*/ AS Condicion,
                   c.NumeroCredito,s.CreadoPor AS IdAsesor,
                   c.TasaNominalAnual,SUM(q.CapitalOriginal-COALESCE(p.Capital,0)) AS Capital,
                   c.EstadoCartera,tc.Segmento,hist.Suspendida,tc.IdTipoCredito,
                   MIN(CASE WHEN q.CapitalOriginal>COALESCE(p.Capital,0)
                                   AND q.Vencimiento<:fecha THEN q.Vencimiento END) AS VencidaDesde
            FROM Credito.Credito c WITH (HOLDLOCK)
            JOIN Credito.CreditoSolicitud s WITH (HOLDLOCK) ON s.IdSolicitud=c.IdSolicitud
            JOIN Credito.TipoCredito tc WITH (HOLDLOCK) ON tc.IdTipoCredito=s.IdTipoCredito
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCredito=c.IdCredito
            LEFT JOIN Pagos p ON p.IdCuota=q.IdCuota
            OUTER APPLY (
                SELECT TOP(1) e.Suspendida FROM Credito.CreditoCarteraEvento e
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
                WHERE e.IdCredito=c.IdCredito AND f.Fecha<=:fecha ORDER BY f.Fecha DESC
            ) hist
            /*REVISION*/
            WHERE (:todas_agencias=1 OR c.IdAgencia IN :agencias) AND c.FechaDesembolso<=:fecha AND (
              c.Estado<>'Anulado' OR EXISTS (
                SELECT 1 FROM Credito.CreditoDesembolso d
                JOIN Transacciones.Transaccion rev ON rev.IdTransaccionRelacionada=d.IdTransaccionDesembolso
                  AND rev.TipoOperacion='Reverso' AND rev.CodigoRespuesta='00'
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=rev.IdFechaContable
                WHERE d.IdCredito=c.IdCredito AND f.Fecha>:fecha
              ))
              AND (q.VigenteDesde IS NULL OR q.VigenteDesde<=:fecha)
              AND (q.ReemplazadaDesde IS NULL OR q.ReemplazadaDesde>:fecha)
              AND NOT EXISTS (
                  SELECT 1 FROM Credito.CreditoAbonoCuotaAnterior h WITH (HOLDLOCK)
                  JOIN Credito.CreditoAbonoPlan a WITH (HOLDLOCK) ON a.IdTransaccion=h.IdTransaccion
                  WHERE h.IdCuota=q.IdCuota AND a.VigenteDesde<=:fecha
                    AND (a.ReversadoDesde IS NULL OR a.ReversadoDesde>:fecha)
              )
            GROUP BY c.IdCredito,c.IdAgencia,c.IdSubProducto,/*CONDICION*/,c.TasaNominalAnual,
                     c.NumeroCredito,s.CreadoPor,
                     c.EstadoCartera,tc.Segmento,hist.Suspendida,tc.IdTipoCredito
            HAVING :incluir_sin_capital=1 OR SUM(q.CapitalOriginal-COALESCE(p.Capital,0))<>0
               OR hist.Suspendida=1 OR c.EstadoCartera='NoDevenga'
            ORDER BY c.IdCredito
        """
    condicion = "c.Condicion"
    revision = ""
    if conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U')")
    ).scalar():
        condicion = "COALESCE(revision.CondicionAnterior,c.Condicion)"
        revision = """
            OUTER APPLY (
                SELECT TOP(1) a.CondicionAnterior
                FROM Credito.CreditoRevisionAplicada a WITH (HOLDLOCK)
                JOIN Credito.CreditoRevisionSolicitud r ON r.IdRevision=a.IdRevision
                WHERE r.IdCredito=c.IdCredito AND a.FechaContable>:fecha
                ORDER BY a.FechaContable,a.IdRevision
            ) revision
        """
    consulta = consulta.replace("/*CONDICION*/", condicion).replace(
        "/*REVISION*/", revision
    )
    return conn.execute(
        text(consulta).bindparams(bindparam("agencias", expanding=True)),
        {
            "fecha": fecha,
            "incluir_sin_capital": int(incluir_sin_capital),
            "todas_agencias": int(agencias is None),
            "agencias": agencias or (),
        },
    ).all()


def _seleccionar(
    conn: Connection, fecha: date, id_fecha: int, actor: int
) -> list[BaseDevengo]:
    filas = cartera_al_corte(conn, fecha)
    bases = []
    umbrales: dict[str, int] = {}
    instante = ahora_ecuador()
    for fila in filas:
        if fila.Capital < 0 or (fila.VencidaDesde is not None and not fila.Segmento):
            raise problema(
                409,
                "DEVENGO_CARTERA_NO_CONCILIADA",
                "Concilie el capital y segmento del crédito.",
            )
        base = BaseDevengo(
            fila.IdCredito,
            fila.Agencia,
            fila.IdSubProducto,
            str(fila.Condicion).upper(),
            fila.Capital,
            fila.TasaNominalAnual,
        )
        suspendida = bool(fila.Suspendida)
        if fila.EstadoCartera == "NoDevenga" and fila.Suspendida is None:
            raise problema(
                409,
                "DEVENGO_CARTERA_NO_CONCILIADA",
                "Falta el asiento histórico de la suspensión.",
            )
        if fila.VencidaDesde is not None and not suspendida:
            segmento = str(fila.Segmento).strip().upper()
            if segmento not in umbrales:
                try:
                    _, umbral = valor_vigente(
                        conn, f"CRE_DIAS_NO_DEVENGA_{segmento}", fecha
                    )
                except HTTPException as error:
                    if error.status_code != 404:
                        raise
                    umbral = None
                if type(umbral) is not int or umbral < 0:
                    raise problema(
                        409,
                        "DEVENGO_UMBRAL_NO_CONFIGURADO",
                        "Falta el umbral vigente de suspensión del segmento.",
                    )
                umbrales[segmento] = umbral
            if (fecha - fila.VencidaDesde).days > umbrales[segmento]:
                transicion(conn, base, fecha, id_fecha, actor, instante, True)
                suspendida = True
        if suspendida and fila.VencidaDesde is None:
            if base.condicion in (
                "REFINANCIADA",
                "REESTRUCTURADA",
            ) and retener_suspension_revision(conn, base.credito, fecha):
                continue
            transicion(conn, base, fecha, id_fecha, actor, instante, False)
            suspendida = False
        if fila.Capital and not suspendida:
            bases.append(base)
    return bases


def dias_pendientes(conn: Connection, inicio: date, fin: date) -> Sequence[Row]:
    if inicio > fin:
        return []

    cantidad = conn.execute(
        text("""
            SELECT COUNT(DISTINCT Fecha)
            FROM Contabilidad.FechaContable WITH (HOLDLOCK)
            WHERE Fecha BETWEEN :inicio AND :fin
        """),
        {"inicio": inicio, "fin": fin},
    ).scalar_one()
    if cantidad != (fin - inicio).days + 1:
        raise problema(
            409,
            "DEVENGO_CALENDARIO_INCOMPLETO",
            "Complete el calendario contable entre las fechas del devengo.",
        )

    return conn.execute(
        text("""
            SELECT f.IdFechaContable,f.Fecha
            FROM Contabilidad.FechaContable f WITH (HOLDLOCK)
            WHERE f.Fecha BETWEEN :inicio AND :fin AND f.EsDiaContable=1
              AND NOT EXISTS (
                  SELECT 1 FROM Credito.CreditoDevengoDia d WITH (HOLDLOCK)
                  WHERE d.IdFechaContable=f.IdFechaContable
              )
            ORDER BY f.Fecha,f.IdFechaContable
        """),
        {"inicio": inicio, "fin": fin},
    ).all()


def aplicar_hasta(conn: Connection, inicio: date, fin: date, actor: int) -> int:
    repository.bloquear_contabilizacion(conn)
    dias = dias_pendientes(conn, inicio, fin)
    total = 0
    for dia in dias:
        if repository.dia_cerrado(conn, dia.IdFechaContable):
            raise problema(
                409,
                "DEVENGO_DIA_CERRADO",
                "Un día omitido ya está cerrado y necesita conciliación.",
            )
        total += contabilizar_dia(
            conn,
            dia.Fecha,
            dia.IdFechaContable,
            actor,
            ahora_ecuador(),
            _seleccionar(conn, dia.Fecha, dia.IdFechaContable, actor),
        )
    return total


def verificar(conn: Connection, dia: cierre_diario.Dia) -> cierre_diario.Resultado:
    inicio = _inicio(conn, dia.fecha)
    if inicio is None:
        return cierre_diario.Resultado(
            "FALLIDO", 1, "Falta la fecha inicial aprobada del devengo de créditos."
        )
    return cierre_diario.Resultado("OK", 0, "Devengo configurado para el cierre.")


def aplicar(
    conn: Connection, dia: cierre_diario.Dia, contexto: cierre_diario.ContextoCierre
) -> None:
    inicio = _inicio(conn, dia.fecha)
    if inicio is not None:
        aplicar_hasta(conn, inicio, dia.fecha, contexto.actor)


def ejecutar() -> Conteo:
    with get_engine("seguridad").connect() as seguridad:
        actor = seguridad.execute(
            text("SELECT UsuarioID FROM Organizacion.Usuarios WHERE KeyUsuario='sys'")
        ).scalar_one_or_none()
    if actor is None:
        raise TareaRechazada("Falta la identidad contable institucional del ejecutor.")
    with get_engine("cooperativa").begin() as conn:
        hoy = obtener_fecha_contable_actual(conn)["fecha"]
        inicio = _inicio(conn, hoy)
        if inicio is None:
            raise TareaRechazada("Falta la fecha de activación de CRE_DEVENGO.")
        total = aplicar_hasta(conn, inicio, hoy - timedelta(days=1), actor)
        return Conteo(procesados=total, modificados=total)
