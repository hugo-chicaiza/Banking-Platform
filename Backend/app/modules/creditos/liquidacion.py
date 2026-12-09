"""Liquidaci?n contractual compartida por seguimiento y cancelaci?n anticipada."""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.creditos.devengo_contractual import interes_del_periodo


class LiquidacionFecha(CamelModel):
    id_credito: int
    fecha_corte: date
    capital_pendiente: Decimal
    principal_vencido: Decimal
    interes_vencido: Decimal
    seguros_vencidos: Decimal
    impuestos_vencidos: Decimal
    mora_pendiente: Decimal
    total_exigible_vencido: Decimal
    interes_ordinario_no_vencido: Decimal
    total_cancelacion: Decimal
    incluye_interes_futuro: bool = False


def calcular_liquidacion(
    conn: Connection,
    id_credito: int,
    fecha_desembolso: date,
    estado: str,
    fecha_corte: date,
) -> LiquidacionFecha:
    if fecha_corte < fecha_desembolso or estado == "Anulado":
        raise problema(
            409,
            "CREDITO_NO_LIQUIDABLE",
            "El crédito no admite liquidación para esta consulta.",
        )
    fila = (
        conn.execute(
            text("""
            WITH PagosValidos AS (
                SELECT p.IdCuota,p.IdCreditoCuotaPago,p.Capital,p.Interes,
                       p.TotalSeguros,p.TotalImpuestos,p.RecargoMora,p.IdMora
                FROM Credito.CreditoCuotaPago p
                LEFT JOIN Credito.CreditoCuotaPagoReverso r
                  ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                 AND r.FechaReverso<=:corte
                WHERE p.FechaPago<=:corte AND r.IdCreditoCuotaPago IS NULL
            ),
            PagosMora AS (
                SELECT pm.IdMora,SUM(pm.MontoMora) AS Monto
                FROM Credito.CreditoCuotaPagoMora pm
                JOIN PagosValidos p ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                GROUP BY pm.IdMora
            ),
            MoraLegacy AS (
                SELECT p.IdMora,SUM(p.RecargoMora) AS Monto
                FROM PagosValidos p WHERE p.IdMora IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM Credito.CreditoCuotaPagoMora pm
                    WHERE pm.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                  )
                GROUP BY p.IdMora
            ),
            Mora AS (
                SELECT SUM(CASE WHEN m.RecargoMora-COALESCE(pm.Monto,0)-COALESCE(ml.Monto,0)>0
                                THEN m.RecargoMora-COALESCE(pm.Monto,0)-COALESCE(ml.Monto,0) ELSE 0 END) AS Pendiente
                FROM Credito.CreditoCuotaMora m
                JOIN Credito.CreditoCuota q ON q.IdCuota=m.IdCuota
                LEFT JOIN PagosMora pm ON pm.IdMora=m.IdMora
                LEFT JOIN MoraLegacy ml ON ml.IdMora=m.IdMora
                WHERE q.IdCredito=:credito AND m.FechaCalculo<=:corte
            ),
            Periodos AS (
                SELECT q.*, LAG(q.Vencimiento,1,:inicio) OVER(ORDER BY q.Numero,q.IdCuota) AS Inicio
                FROM Credito.CreditoCuota q WHERE q.IdCredito=:credito
                  AND (q.VigenteDesde IS NULL OR q.VigenteDesde<=:corte)
                  AND (q.ReemplazadaDesde IS NULL OR q.ReemplazadaDesde>:corte)
                  AND NOT EXISTS (
                    SELECT 1 FROM Credito.CreditoAbonoCuotaAnterior h
                    JOIN Credito.CreditoAbonoPlan a ON a.IdTransaccion=h.IdTransaccion
                    WHERE h.IdCuota=q.IdCuota AND a.VigenteDesde<=:corte
                      AND (a.ReversadoDesde IS NULL OR a.ReversadoDesde>:corte)
                  )
            ),
            Resumen AS (
                SELECT
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.CapitalOriginal-COALESCE(p.Capital,0) ELSE 0 END) AS PrincipalVencido,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.Interes-COALESCE(p.Interes,0) ELSE 0 END) AS InteresVencido,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.TotalSeguros-COALESCE(p.Seguros,0) ELSE 0 END) AS SegurosVencidos,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.TotalImpuestos-COALESCE(p.Impuestos,0) ELSE 0 END) AS ImpuestosVencidos,
                    SUM(q.CapitalOriginal)-COALESCE(SUM(p.Capital),0) AS CapitalPendiente
                FROM Periodos q
                OUTER APPLY (
                    SELECT SUM(v.Capital) Capital,SUM(v.Interes) Interes,
                           SUM(v.TotalSeguros) Seguros,SUM(v.TotalImpuestos) Impuestos
                    FROM PagosValidos v WHERE v.IdCuota=q.IdCuota
                ) p
                WHERE q.IdCredito=:credito
            )
            SELECT COALESCE(r.CapitalPendiente,0) AS CapitalPendiente,
                   COALESCE(r.PrincipalVencido,0) AS PrincipalVencido,
                   COALESCE(r.InteresVencido,0) AS InteresVencido,
                   COALESCE(r.SegurosVencidos,0) AS SegurosVencidos,
                   COALESCE(r.ImpuestosVencidos,0) AS ImpuestosVencidos,
                   COALESCE(m.Pendiente,0) AS MoraPendiente,
                   periodo.Inicio AS InicioPeriodo,
                   periodo.Vencimiento AS FinPeriodo,
                   periodo.Interes AS InteresPeriodo,
                   periodo.Pagado AS InteresPagadoPeriodo,
                   periodo.InteresPrevio AS InteresPrevioPeriodo
            FROM Resumen r CROSS JOIN Mora m
            OUTER APPLY (
                SELECT TOP(1)
                       CASE WHEN q.InteresDevengadoAlInicio IS NULL THEN q.Inicio
                            ELSE q.VigenteDesde END AS Inicio,
                       q.Vencimiento,q.Interes,COALESCE(q.InteresDevengadoAlInicio,0) AS InteresPrevio,
                       COALESCE((SELECT SUM(v.Interes) FROM PagosValidos v
                                 WHERE v.IdCuota=q.IdCuota),0) AS Pagado
                FROM Periodos q WHERE q.Vencimiento>:corte
                ORDER BY q.Numero,q.IdCuota
            ) periodo
        """),
            {
                "corte": fecha_corte,
                "credito": id_credito,
                "inicio": fecha_desembolso,
            },
        )
        .mappings()
        .one()
    )
    valores = {
        k: Decimal(str(v or 0))
        for k, v in fila.items()
        if k not in {"InicioPeriodo", "FinPeriodo"}
    }
    if any(valor < 0 for valor in valores.values()):
        raise problema(
            409,
            "SALDO_CREDITO_INCONSISTENTE",
            "La historia de pagos supera el saldo contractual; solicite conciliación.",
        )
    total = sum(
        (
            valores[k]
            for k in (
                "PrincipalVencido",
                "InteresVencido",
                "SegurosVencidos",
                "ImpuestosVencidos",
                "MoraPendiente",
            )
        ),
        Decimal(0),
    )
    interes_no_vencido = Decimal(0)
    if fila.get("FinPeriodo") is not None:
        try:
            interes_no_vencido = max(
                Decimal(0),
                valores.get("InteresPrevioPeriodo", Decimal(0))
                + interes_del_periodo(
                    fila["InicioPeriodo"],
                    fila["FinPeriodo"],
                    fecha_corte,
                    valores["InteresPeriodo"]
                    - valores.get("InteresPrevioPeriodo", Decimal(0)),
                )
                - valores["InteresPagadoPeriodo"],
            )
        except ValueError:
            raise problema(
                409, "PLAN_CREDITO_INCONSISTENTE", "El período del plan no es válido."
            ) from None
    cancelacion = (
        total
        - valores["PrincipalVencido"]
        + valores["CapitalPendiente"]
        + interes_no_vencido
    )
    return LiquidacionFecha(
        id_credito=id_credito,
        fecha_corte=fecha_corte,
        capital_pendiente=valores["CapitalPendiente"],
        principal_vencido=valores["PrincipalVencido"],
        interes_vencido=valores["InteresVencido"],
        seguros_vencidos=valores["SegurosVencidos"],
        impuestos_vencidos=valores["ImpuestosVencidos"],
        mora_pendiente=valores["MoraPendiente"],
        total_exigible_vencido=total,
        interes_ordinario_no_vencido=interes_no_vencido,
        total_cancelacion=cancelacion,
    )
