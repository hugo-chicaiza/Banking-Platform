"""Reportes de caja y transacciones CAJ-01 y TRX-01 (E8-04)."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import agencia_de_consulta, exigir_agencia
from app.modules.caja import service as caja_service
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar

_CENTAVO = Decimal("0.01")
_CERO = Decimal("0.00")
_ROLES_GLOBALES = frozenset({"CONTADOR", "AUDITOR", "ADMIN"})

_SQL_JORNADAS_DIA = text(
    """
    SELECT j.IdJornadaCaja,
           RTRIM(j.IdAgencia) AS IdAgencia,
           j.IdUsuario,
           j.IdCajaFisica,
           cf.CodigoCaja,
           j.Estado,
           j.DineroInicial,
           cc.IdCuadreCaja,
           cc.SaldoInicial,
           cc.TotalDotaciones,
           cc.TotalDepositos,
           cc.TotalRetiros,
           cc.TotalPagos,
           cc.TotalDevolucionesBoveda,
           cc.SaldoFinalFisico,
           cc.DiferenciaDinero,
           cc.EstadoCuadre,
           cc.IdAutorizadoPor
    FROM Caja.JornadasCaja AS j
    LEFT JOIN Caja.CajaFisica AS cf
      ON cf.IdCajaFisica = j.IdCajaFisica
    LEFT JOIN Caja.CuadreCaja AS cc
      ON cc.IdJornadaCaja = j.IdJornadaCaja
    LEFT JOIN Contabilidad.FechaContable AS fc
      ON fc.IdFechaContable = cc.IdFechaContable
    WHERE (:agencia IS NULL OR RTRIM(j.IdAgencia) = :agencia)
      AND COALESCE(fc.Fecha, CAST(j.FechaHoraApertura AS date)) = :fecha
      AND j.Estado <> 'CANCELADA'
    ORDER BY RTRIM(j.IdAgencia) ASC, j.IdJornadaCaja ASC
    """
)

_SQL_BOVEDAS_DIA = text(
    """
    SELECT b.IdBoveda,
           RTRIM(b.IdAgencia) AS IdAgencia,
           b.CodigoBoveda,
           b.Estado,
           COALESCE(
               primero_dia.SaldoAnterior,
               ultimo_previo.SaldoPosterior,
               primero_posterior.SaldoAnterior,
               b.SaldoActual
           ) AS SaldoInicio,
           COALESCE(
               ultimo_dia.SaldoPosterior,
               primero_posterior.SaldoAnterior,
               b.SaldoActual
           ) AS SaldoFin
    FROM Boveda.Boveda AS b
    OUTER APPLY (
        SELECT TOP (1) mb.SaldoAnterior
        FROM Boveda.MovimientoBoveda AS mb
        LEFT JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = mb.IdFechaContable
        WHERE mb.IdBoveda = b.IdBoveda
          AND COALESCE(fc.Fecha, CAST(mb.FechaMovimiento AS date)) = :fecha
        ORDER BY mb.IdMovimiento ASC
    ) AS primero_dia
    OUTER APPLY (
        SELECT TOP (1) mb.SaldoPosterior
        FROM Boveda.MovimientoBoveda AS mb
        LEFT JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = mb.IdFechaContable
        WHERE mb.IdBoveda = b.IdBoveda
          AND COALESCE(fc.Fecha, CAST(mb.FechaMovimiento AS date)) < :fecha
        ORDER BY mb.IdMovimiento DESC
    ) AS ultimo_previo
    OUTER APPLY (
        SELECT TOP (1) mb.SaldoPosterior
        FROM Boveda.MovimientoBoveda AS mb
        LEFT JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = mb.IdFechaContable
        WHERE mb.IdBoveda = b.IdBoveda
          AND COALESCE(fc.Fecha, CAST(mb.FechaMovimiento AS date)) <= :fecha
        ORDER BY mb.IdMovimiento DESC
    ) AS ultimo_dia
    OUTER APPLY (
        SELECT TOP (1) mb.SaldoAnterior
        FROM Boveda.MovimientoBoveda AS mb
        LEFT JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = mb.IdFechaContable
        WHERE mb.IdBoveda = b.IdBoveda
          AND COALESCE(fc.Fecha, CAST(mb.FechaMovimiento AS date)) > :fecha
        ORDER BY mb.IdMovimiento ASC
    ) AS primero_posterior
    WHERE b.Estado <> 'E'
      AND (:agencia IS NULL OR RTRIM(b.IdAgencia) = :agencia)
    ORDER BY RTRIM(b.IdAgencia) ASC, b.CodigoBoveda ASC, b.IdBoveda ASC
    """
)

_SQL_TRANSACCIONES_PERIODO = text(
    """
    SELECT mov.IdOrden,
           mov.FechaContable,
           mov.FechaHoraSistema,
           mov.Agencia,
           mov.Canal,
           mov.Cajero,
           mov.TipoTransaccion,
           mov.TipoOperacion,
           mov.Estado,
           mov.NumeroComprobante,
           mov.NumeroCuenta,
           mov.CodigoRespuesta,
           mov.MotivoReverso,
           mov.Monto
    FROM (
        SELECT t.IdTransaccion AS IdOrden,
               fc.Fecha AS FechaContable,
               t.FechaHoraSistema,
               COALESCE(NULLIF(RTRIM(t.IdAgencia), ''), RTRIM(c.IdAgencia)) AS Agencia,
               ca.CodigoCanal AS Canal,
               t.CreadoPor AS Cajero,
               t.TipoTransaccion,
               t.TipoOperacion,
               t.Estado,
               t.NumeroComprobante,
               c.NumeroCuenta,
               t.CodigoRespuesta,
               t.MotivoReverso,
               t.Monto
        FROM Transacciones.Transaccion AS t
        JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = t.IdFechaContable
        LEFT JOIN Cuentas.Cuenta AS c
          ON c.IdCuenta = t.IdCuenta
        LEFT JOIN Canal.Canal AS ca
          ON ca.IdCanal = t.IdCanal
        WHERE fc.Fecha >= :desde
          AND fc.Fecha <= :hasta
        UNION ALL
        SELECT -r.IdRechazo AS IdOrden,
               CAST(r.FechaHora AS date) AS FechaContable,
               r.FechaHora AS FechaHoraSistema,
               RTRIM(r.IdAgencia) AS Agencia,
               COALESCE(ca.CodigoCanal, 'VENT') AS Canal,
               r.IdCajero AS Cajero,
               r.TipoTransaccion,
               'Normal' AS TipoOperacion,
               'Rechazada' AS Estado,
               NULL AS NumeroComprobante,
               CAST(r.CuentaSolicitada AS varchar(30)) AS NumeroCuenta,
               r.CodigoRespuesta,
               NULL AS MotivoReverso,
               r.Monto
        FROM Transacciones.RechazoVentanillaSinCuenta AS r
        LEFT JOIN Canal.Canal AS ca
          ON ca.CodigoCanal = 'VENT'
        WHERE CAST(r.FechaHora AS date) >= :desde
          AND CAST(r.FechaHora AS date) <= :hasta
    ) AS mov
    WHERE (:agencia IS NULL OR mov.Agencia = :agencia)
      AND (:cajero IS NULL OR mov.Cajero = :cajero)
      AND (:canal IS NULL OR mov.Canal = :canal)
      AND (:tipo IS NULL OR mov.TipoTransaccion = :tipo)
      AND (:estado IS NULL OR mov.Estado = :estado)
    ORDER BY mov.FechaContable ASC, mov.FechaHoraSistema ASC, mov.IdOrden ASC
    """
)

_SQL_ASIENTOS_POR_TIPO = text(
    """
    SELECT unicos.TipoTransaccion,
           COALESCE(SUM(unicos.TotalDebito), 0) AS TotalContable
    FROM (
        SELECT DISTINCT
               a.IdAsientoContable,
               t.TipoTransaccion,
               a.TotalDebito
        FROM Contabilidad.AsientoContable AS a
        JOIN Contabilidad.FechaContable AS fc
          ON fc.IdFechaContable = a.IdFechaContable
        LEFT JOIN Contabilidad.MovimientosContables AS m
          ON m.IdAsientoContable = a.IdAsientoContable
         AND m.IdTransaccion IS NOT NULL
        JOIN Transacciones.Transaccion AS t
          ON t.IdTransaccion = a.IdTransaccion
          OR t.IdTransaccion = m.IdTransaccion
          OR (t.TipoTransaccion = 'Transferencia_Recibida'
              AND t.IdTransaccionRelacionada IN (a.IdTransaccion, m.IdTransaccion))
        LEFT JOIN Cuentas.Cuenta AS c
          ON c.IdCuenta = t.IdCuenta
        LEFT JOIN Canal.Canal AS ca
          ON ca.IdCanal = t.IdCanal
        WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
          AND fc.Fecha >= :desde
          AND fc.Fecha <= :hasta
          AND (:agencia IS NULL OR COALESCE(NULLIF(RTRIM(t.IdAgencia), ''), RTRIM(c.IdAgencia)) = :agencia)
          AND (:cajero IS NULL OR t.CreadoPor = :cajero)
          AND (:canal IS NULL OR ca.CodigoCanal = :canal)
          AND (:tipo IS NULL OR t.TipoTransaccion = :tipo)
          AND (:estado IS NULL OR t.Estado = :estado)
    ) AS unicos
    GROUP BY unicos.TipoTransaccion
    ORDER BY unicos.TipoTransaccion ASC
    """
)


def _dinero(valor: Any) -> Decimal:
    return caja_service.decimal(valor or 0).quantize(_CENTAVO, rounding=ROUND_HALF_UP)


def _limpiar_texto(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _alcance_agencia(usuario: Usuario, pedida: Any) -> str | None:
    agencia_pedida = _limpiar_texto(pedida)
    alcance = agencia_de_consulta(usuario, agencia_pedida)
    if not (set(usuario.roles) & _ROLES_GLOBALES) and alcance != exigir_agencia(
        usuario
    ):
        raise problema(403, "SIN_ACCESO_AGENCIA", "No tiene acceso a esa agencia.")
    return alcance


def fuente_parte_diario_caja(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """CAJ-01: parte diario por jornada reutilizando el cuadre y saldos de bóveda."""
    fecha: date = filtros["fecha"]
    agencia = _alcance_agencia(usuario, filtros.get("agencia"))

    jornadas = (
        conn.execute(_SQL_JORNADAS_DIA, {"fecha": fecha, "agencia": agencia})
        .mappings()
        .all()
    )
    bovedas = (
        conn.execute(_SQL_BOVEDAS_DIA, {"fecha": fecha, "agencia": agencia})
        .mappings()
        .all()
    )

    filas: list[dict[str, Any]] = []
    for j in jornadas:
        if j.get("IdCuadreCaja") is not None:
            totales = {str(k): v for k, v in j.items()}
            contado = (
                _dinero(j["SaldoFinalFisico"])
                if j.get("SaldoFinalFisico") is not None
                else None
            )
            diferencia = (
                _dinero(j["DiferenciaDinero"])
                if j.get("DiferenciaDinero") is not None
                else None
            )
            autorizado_por = j.get("IdAutorizadoPor")
            estado = str(j.get("EstadoCuadre") or j.get("Estado") or "")
        else:
            totales = caja_service.totales_cuadre_jornada(conn, int(j["IdJornadaCaja"]))
            contado = None
            diferencia = None
            autorizado_por = None
            estado = str(j.get("Estado") or "")

        teorico = caja_service.saldo_esperado(totales)
        codigo_caja = _limpiar_texto(j.get("CodigoCaja")) or f"Caja {j['IdCajaFisica']}"
        filas.append(
            {
                "tipo": "Jornada",
                "agencia": str(j["IdAgencia"] or "").strip(),
                "idJornada": int(j["IdJornadaCaja"]),
                "caja": codigo_caja,
                "cajero": int(j["IdUsuario"]),
                "estado": estado,
                "apertura": _dinero(totales["SaldoInicial"]),
                "dotaciones": _dinero(totales["TotalDotaciones"]),
                "depositos": _dinero(totales["TotalDepositos"]),
                "retiros": _dinero(totales["TotalRetiros"]),
                "pagos": _dinero(totales["TotalPagos"]),
                "devoluciones": _dinero(totales["TotalDevolucionesBoveda"]),
                "teorico": teorico,
                "contado": contado,
                "diferencia": diferencia,
                "autorizadoPor": autorizado_por,
                "bovedaInicio": None,
                "bovedaFin": None,
            }
        )

    for b in bovedas:
        filas.append(
            {
                "tipo": "Bóveda",
                "agencia": str(b["IdAgencia"] or "").strip(),
                "idJornada": None,
                "caja": str(b["CodigoBoveda"] or f"BOV-{b['IdBoveda']}").strip(),
                "cajero": None,
                "estado": str(b.get("Estado") or ""),
                "apertura": None,
                "dotaciones": None,
                "depositos": None,
                "retiros": None,
                "pagos": None,
                "devoluciones": None,
                "teorico": None,
                "contado": None,
                "diferencia": None,
                "autorizadoPor": None,
                "bovedaInicio": _dinero(b["SaldoInicio"]),
                "bovedaFin": _dinero(b["SaldoFin"]),
            }
        )

    return filas


def fuente_listado_transacciones(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """TRX-01: listado detallado con rechazos/reversos y resumen por tipo vs asientos."""
    desde: date = filtros["desde"]
    hasta: date = filtros["hasta"]
    agencia = _alcance_agencia(usuario, filtros.get("agencia"))
    cajero = filtros.get("cajero")
    canal = _limpiar_texto(filtros.get("canal"))
    tipo = _limpiar_texto(filtros.get("tipo"))
    estado = _limpiar_texto(filtros.get("estado"))

    params = {
        "desde": desde,
        "hasta": hasta,
        "agencia": agencia,
        "cajero": cajero,
        "canal": canal,
        "tipo": tipo,
        "estado": estado,
    }
    transacciones = conn.execute(_SQL_TRANSACCIONES_PERIODO, params).mappings().all()
    asientos = conn.execute(_SQL_ASIENTOS_POR_TIPO, params).mappings().all()

    contable_por_tipo: dict[str, Decimal] = {
        str(a["TipoTransaccion"]): _dinero(a["TotalContable"]) for a in asientos
    }
    totales_tipo: dict[str, Decimal] = {}
    conteo_tipo: dict[str, int] = {}
    rechazadas_tipo: dict[str, int] = {}

    filas: list[dict[str, Any]] = []
    for trx in transacciones:
        tipo_trx = str(trx["TipoTransaccion"] or "")
        estado_trx = str(trx["Estado"] or "")
        monto = _dinero(trx["Monto"])
        conteo_tipo[tipo_trx] = conteo_tipo.get(tipo_trx, 0) + 1
        if estado_trx.strip().upper() == "RECHAZADA":
            rechazadas_tipo[tipo_trx] = rechazadas_tipo.get(tipo_trx, 0) + 1
        else:
            totales_tipo[tipo_trx] = totales_tipo.get(tipo_trx, _CERO) + monto
        filas.append(
            {
                "seccion": "Detalle",
                "fechaContable": trx["FechaContable"],
                "fechaHora": trx["FechaHoraSistema"],
                "agencia": str(trx["Agencia"] or "").strip(),
                "canal": _limpiar_texto(trx.get("Canal")),
                "cajero": trx.get("Cajero"),
                "tipo": tipo_trx,
                "tipoOperacion": _limpiar_texto(trx.get("TipoOperacion")),
                "estado": estado_trx,
                "comprobante": _limpiar_texto(trx.get("NumeroComprobante")),
                "cuenta": _limpiar_texto(trx.get("NumeroCuenta")),
                "codigoRespuesta": _limpiar_texto(trx.get("CodigoRespuesta")),
                "motivoReverso": _limpiar_texto(trx.get("MotivoReverso")),
                "monto": monto,
                "cantidad": None,
                "rechazadas": None,
                "totalTipo": None,
                "totalContable": None,
                "diferenciaContable": None,
            }
        )

    for tipo_trx in sorted(set(conteo_tipo) | set(contable_por_tipo)):
        total_tipo = totales_tipo.get(tipo_trx, _CERO)
        total_contable = contable_por_tipo.get(tipo_trx, _CERO)
        filas.append(
            {
                "seccion": "Resumen por tipo",
                "fechaContable": hasta,
                "fechaHora": None,
                "agencia": agencia or "Todas",
                "canal": canal,
                "cajero": cajero,
                "tipo": tipo_trx,
                "tipoOperacion": None,
                "estado": estado,
                "comprobante": None,
                "cuenta": None,
                "codigoRespuesta": None,
                "motivoReverso": None,
                "monto": None,
                "cantidad": conteo_tipo.get(tipo_trx, 0),
                "rechazadas": rechazadas_tipo.get(tipo_trx, 0),
                "totalTipo": total_tipo,
                "totalContable": total_contable,
                "diferenciaContable": (total_tipo - total_contable).quantize(
                    _CENTAVO, rounding=ROUND_HALF_UP
                ),
            }
        )

    return filas


REPORTE_CAJ_01 = registrar(
    Definicion(
        codigo="CAJ-01",
        base="cooperativa",
        sql="",
        fuente=fuente_parte_diario_caja,
        columnas=(
            Columna("tipo", "Tipo", "texto"),
            Columna("agencia", "Agencia", "texto"),
            Columna("idJornada", "Jornada", "numero"),
            Columna("caja", "Caja / Bóveda", "texto"),
            Columna("cajero", "Cajero", "numero"),
            Columna("estado", "Estado", "texto"),
            Columna("apertura", "Apertura", "numero", total=True),
            Columna("dotaciones", "Dotaciones", "numero", total=True),
            Columna("depositos", "Depósitos", "numero", total=True),
            Columna("retiros", "Retiros", "numero", total=True),
            Columna("pagos", "Pagos", "numero", total=True),
            Columna("devoluciones", "Devoluciones", "numero", total=True),
            Columna("teorico", "Efectivo teórico", "numero", total=True),
            Columna("contado", "Efectivo contado", "numero", total=True),
            Columna("diferencia", "Diferencia", "numero", total=True),
            Columna("autorizadoPor", "Autorizado por", "numero"),
            Columna("bovedaInicio", "Bóveda inicio", "numero"),
            Columna("bovedaFin", "Bóveda fin", "numero"),
        ),
        filtros=(
            Filtro("fecha", "Fecha contable", "fecha", obligatorio=True),
            Filtro("agencia", "Agencia", "texto", obligatorio=False),
        ),
        orden=("agencia", "tipo", "idJornada", "caja"),
        filtro_desde="fecha",
        filtro_hasta="fecha",
    )
)

REPORTE_TRX_01 = registrar(
    Definicion(
        codigo="TRX-01",
        base="cooperativa",
        sql="",
        fuente=fuente_listado_transacciones,
        columnas=(
            Columna("seccion", "Sección", "texto"),
            Columna("fechaContable", "Fecha contable", "fecha"),
            Columna("fechaHora", "Fecha y hora", "fecha"),
            Columna("agencia", "Agencia", "texto"),
            Columna("canal", "Canal", "texto"),
            Columna("cajero", "Cajero", "numero"),
            Columna("tipo", "Tipo", "texto"),
            Columna("tipoOperacion", "Operación", "texto"),
            Columna("estado", "Estado", "texto"),
            Columna("comprobante", "Comprobante", "texto"),
            Columna("cuenta", "Cuenta", "texto", sensible="documento"),
            Columna("codigoRespuesta", "Respuesta", "texto"),
            Columna("motivoReverso", "Motivo del reverso", "texto"),
            Columna("monto", "Monto", "numero", total=True),
            Columna("cantidad", "Cantidad", "numero"),
            Columna("rechazadas", "Rechazadas", "numero"),
            Columna("totalTipo", "Total por tipo", "numero"),
            Columna("totalContable", "Total contable", "numero"),
            Columna("diferenciaContable", "Diferencia contable", "numero"),
        ),
        filtros=(
            Filtro("desde", "Desde", "fecha", obligatorio=True),
            Filtro("hasta", "Hasta", "fecha", obligatorio=True),
            Filtro("agencia", "Agencia", "texto", obligatorio=False),
            Filtro("cajero", "Cajero", "entero", obligatorio=False),
            Filtro("canal", "Canal", "texto", obligatorio=False),
            Filtro("tipo", "Tipo", "texto", obligatorio=False),
            Filtro("estado", "Estado", "texto", obligatorio=False),
        ),
        orden=("seccion", "fechaContable", "fechaHora", "tipo", "comprobante"),
        filtro_desde="desde",
        filtro_hasta="hasta",
    )
)
