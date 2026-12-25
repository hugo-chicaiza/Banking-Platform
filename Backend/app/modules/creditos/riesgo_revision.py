"""Evidencia histórica para mejorar la calificación de créditos revisados."""

from datetime import date

from sqlalchemy import Connection, text

from app.core.api.errors import problema

_DESDE = text("""
    WITH Cortes AS (
        SELECT f.Fecha, h.Categoria
        FROM Credito.CreditoClasificacion h
        JOIN Credito.CreditoCorteMensual m ON m.Anio=h.Anio AND m.Mes=h.Mes
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=m.IdFechaContable
        WHERE h.IdCredito=:credito AND f.Fecha<:corte
    )
    SELECT TOP (1) a.FechaContable AS Revision, actual.Categoria,
        cambio.Fecha AS DesdeCategoria
    FROM Credito.CreditoRevisionAplicada a
    JOIN Credito.CreditoRevisionSolicitud r ON r.IdRevision=a.IdRevision
    OUTER APPLY (SELECT TOP (1) Fecha,Categoria FROM Cortes ORDER BY Fecha DESC) actual
    OUTER APPLY (
        SELECT MIN(Fecha) AS Fecha FROM Cortes
        WHERE Fecha>COALESCE((SELECT MAX(Fecha) FROM Cortes
                             WHERE Categoria<>actual.Categoria), CONVERT(date,'00010101'))
    ) cambio
    WHERE r.IdCredito=:credito AND a.FechaContable<=:corte
    ORDER BY a.FechaContable DESC,a.IdRevision DESC
""")

_CUOTAS = text("""
    SELECT TOP (3) q.Numero,q.Vencimiento,pl.Version,
        CASE WHEN p.Cantidad>0
                  AND p.Capital=q.CapitalOriginal AND p.Interes=q.Interes
                  AND p.Seguro=q.TotalSeguros AND p.Impuesto=q.TotalImpuestos
                  AND p.DiasMora=0 AND p.Recargo=0 THEN 1 ELSE 0 END AS Puntual
    FROM Credito.CreditoCuota q
    JOIN Credito.CreditoPlanAmortizacion pl ON pl.IdPlanCuota=q.IdPlanCuota
    OUTER APPLY (
        SELECT COUNT_BIG(*) AS Cantidad,SUM(p.Capital) AS Capital,SUM(p.Interes) AS Interes,
               SUM(p.TotalSeguros) AS Seguro,SUM(p.TotalImpuestos) AS Impuesto,
               MAX(p.DiasMora) AS DiasMora,SUM(p.RecargoMora) AS Recargo
        FROM Credito.CreditoCuotaPago p
        WHERE p.IdCuota=q.IdCuota AND p.FechaPago BETWEEN q.VigenteDesde AND q.Vencimiento
          AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                          WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                            AND r.FechaReverso<=:corte)
    ) p
    WHERE q.IdCredito=:credito AND q.Vencimiento>:desde AND q.Vencimiento<=:corte
      AND q.VigenteDesde>=:revision
      AND (q.ReemplazadaDesde IS NULL OR q.ReemplazadaDesde>:corte)
      AND NOT EXISTS (
          SELECT 1 FROM Credito.CreditoAbonoCuotaAnterior h
          JOIN Credito.CreditoAbonoPlan a ON a.IdTransaccion=h.IdTransaccion
          WHERE h.IdCuota=q.IdCuota AND a.VigenteDesde<=:corte
            AND (a.ReversadoDesde IS NULL OR a.ReversadoDesde>:corte)
      )
    ORDER BY q.Vencimiento DESC,q.Numero DESC,q.IdCuota DESC
""")


def evaluar(
    conn: Connection,
    *,
    credito: int,
    corte: date,
    categoria: str | None,
    dias_mora: int,
) -> bool:
    historia = conn.execute(_DESDE, {"credito": credito, "corte": corte}).one_or_none()
    if (
        historia is None
        or historia.DesdeCategoria is None
        or categoria is None
        or historia.Categoria != categoria
    ):
        raise problema(
            409,
            "CATEGORIA_RIESGO_HISTORICA_NO_CONCILIADA",
            "Concilie la revisión aplicada y su historial de calificación.",
        )
    if dias_mora:
        return False
    cuotas = conn.execute(
        _CUOTAS,
        {
            "credito": credito,
            "corte": corte,
            "revision": historia.Revision,
            "desde": max(historia.Revision, historia.DesdeCategoria),
        },
    ).all()
    if len(cuotas) != 3 or not all(cuota.Puntual for cuota in cuotas):
        return False
    ultima, anterior, primera = cuotas
    return (
        ultima.Version == anterior.Version == primera.Version
        and ultima.Numero == anterior.Numero + 1 == primera.Numero + 2
    )
