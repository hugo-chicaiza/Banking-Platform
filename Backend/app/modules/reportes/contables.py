"""Reportes contables CON-01 y CON-02 (E8-05)."""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.core.security.auth import Usuario
from app.modules.auth.agencias import agencia_consulta_asientos
from app.modules.contabilidad import libros
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar

_CENTAVO = Decimal("0.01")
_CERO = Decimal("0.00")

_CLASES_EFECTIVO: dict[str, str] = {
    "110105": "Sin clasificar",
    "11010505": "Bóveda",
    "11010510": "Ventanilla",
    "11010515": "Cajero automático",
}
_ORDEN_CLASES = ("110105", "11010505", "11010510", "11010515")

_SQL_DIA_ABIERTO = text(
    """
    SELECT TOP (1) 1 AS abierto
    FROM Contabilidad.FechaContable AS f
    WHERE f.EsDiaContable = 1
      AND f.Fecha >= :desde
      AND f.Fecha <= :hasta
      AND NOT EXISTS (
          SELECT 1
          FROM Contabilidad.CierreDiario AS c
          WHERE c.IdFechaContable = f.IdFechaContable
            AND c.Estado = 'CERRADO'
      )
    """
)

_SQL_MAYOR_EFECTIVO = text(
    """
    SELECT RTRIM(m.IdAgencia) AS IdAgencia,
           cc.CodigoCuenta,
           ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto
                           ELSE -m.Monto END), 0) AS Contable
    FROM Contabilidad.MovimientosContables AS m
    JOIN Contabilidad.AsientoContable AS a
        ON a.IdAsientoContable = m.IdAsientoContable
       AND a.Estado IN ('CONTABILIZADO', 'REVERSADO')
    JOIN Contabilidad.CuentasContables AS cc
        ON cc.IdCuentaContable = m.IdCuentaContable
       AND cc.CodigoCuenta IN ('110105', '11010505', '11010510', '11010515')
    WHERE (:agencia IS NULL OR RTRIM(m.IdAgencia) = :agencia)
    GROUP BY RTRIM(m.IdAgencia), cc.CodigoCuenta
    ORDER BY RTRIM(m.IdAgencia), cc.CodigoCuenta
    """
)

_SQL_BOVEDAS = text(
    """
    SELECT RTRIM(b.IdAgencia) AS IdAgencia,
           b.IdBoveda,
           b.CodigoBoveda,
           b.SaldoActual AS Fisico
    FROM Boveda.Boveda AS b
    WHERE (:agencia IS NULL OR RTRIM(b.IdAgencia) = :agencia)
    ORDER BY RTRIM(b.IdAgencia), b.IdBoveda
    """
)

_SQL_VENTANILLAS = text(
    """
    SELECT RTRIM(j.IdAgencia) AS IdAgencia,
           j.IdJornadaCaja,
           j.IdUsuario,
           j.IdCajaFisica,
           j.DineroInicial
           + ISNULL(dt.Monto, 0)
           + ISNULL(mv.Monto, 0)
           - ISNULL(dv.Monto, 0) AS Fisico
    FROM Caja.JornadasCaja AS j
    OUTER APPLY (
        SELECT SUM(d.Monto) AS Monto
        FROM Caja.DotacionesCaja AS d
        WHERE d.IdJornadaCaja = j.IdJornadaCaja
          AND d.Estado <> 'ANULADA'
          AND d.TipoDotacion = 'ADICIONAL'
    ) AS dt
    OUTER APPLY (
        SELECT SUM(CASE WHEN t.Naturaleza = 'I' THEN m.Monto
                        ELSE -m.Monto END) AS Monto
        FROM Caja.MovimientosCaja AS m
        JOIN Caja.TipoMovimientoCaja AS t
            ON t.IdTipoMovimientoCaja = m.IdTipoMovimiento
        WHERE m.IdJornadaCaja = j.IdJornadaCaja
    ) AS mv
    OUTER APPLY (
        SELECT SUM(v.Monto) AS Monto
        FROM Caja.DevolucionesCaja AS v
        WHERE v.IdJornadaCaja = j.IdJornadaCaja
          AND v.Estado <> 'ANULADA'
    ) AS dv
    WHERE j.Estado = 'ABIERTA'
      AND (:agencia IS NULL OR RTRIM(j.IdAgencia) = :agencia)
    ORDER BY RTRIM(j.IdAgencia), j.IdJornadaCaja
    """
)

_SQL_CAJEROS = text(
    """
    SELECT RTRIM(a.IdAgencia) AS IdAgencia,
           a.IdATM,
           a.CodigoATM,
           ISNULL(SUM(g.CantidadActual * d.Valor), 0) AS Fisico
    FROM ATM.ATM AS a
    LEFT JOIN ATM.Gaveta AS g
        ON g.IdATM = a.IdATM
    LEFT JOIN Catalogo.Denominacion AS d
        ON d.IdDenominacion = g.IdDenominacion
    WHERE (:agencia IS NULL OR RTRIM(a.IdAgencia) = :agencia)
    GROUP BY RTRIM(a.IdAgencia), a.IdATM, a.CodigoATM
    ORDER BY RTRIM(a.IdAgencia), a.IdATM
    """
)

_SQL_TRANSACCIONES_SIN_ASIENTO = text(
    """
    IF OBJECT_ID(N'Contabilidad.vw_TransaccionesSinAsiento', N'V') IS NOT NULL
        SELECT IdTransaccion,
               NumeroComprobante,
               TipoTransaccion,
               Monto,
               IdFechaContable,
               RTRIM(IdAgencia) AS IdAgencia
        FROM Contabilidad.vw_TransaccionesSinAsiento
        WHERE (:agencia IS NULL OR RTRIM(IdAgencia) = :agencia)
        ORDER BY IdTransaccion;
    ELSE
        SELECT CAST(NULL AS bigint) AS IdTransaccion,
               CAST(NULL AS varchar(30)) AS NumeroComprobante,
               CAST(NULL AS varchar(50)) AS TipoTransaccion,
               CAST(NULL AS decimal(18, 2)) AS Monto,
               CAST(NULL AS int) AS IdFechaContable,
               CAST(NULL AS varchar(3)) AS IdAgencia
        WHERE 1 = 0;
    """
)

# Los asientos de operaciones monetarias usan Origen de plantilla CAJA, ATM,
# CUENTAS, CREDITO o TARJETA; MANUAL, AJUSTE, BOVEDA y CIERRE no provienen de
# Transacciones.Transaccion.
_SQL_ASIENTOS_SIN_TRANSACCION = text(
    """
    SELECT a.IdAsientoContable,
           a.NumeroAsiento,
           a.Origen,
           RTRIM(a.IdAgencia) AS IdAgencia,
           a.TotalDebito
    FROM Contabilidad.AsientoContable AS a
    WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
      AND a.Origen IN ('CAJA', 'ATM', 'CUENTAS', 'CREDITO', 'TARJETA')
      AND a.IdTransaccion IS NULL
      AND NOT EXISTS (
          SELECT 1
          FROM Contabilidad.MovimientosContables AS m
          WHERE m.IdAsientoContable = a.IdAsientoContable
            AND m.IdTransaccion IS NOT NULL
      )
      AND (:agencia IS NULL OR RTRIM(a.IdAgencia) = :agencia)
    ORDER BY a.IdAsientoContable
    """
)


def _dinero(valor: Any) -> Decimal:
    return Decimal(str(valor or 0)).quantize(_CENTAVO)


def _limpiar_agencia(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _estado_balance(conn: Connection, desde: date, hasta: date) -> str:
    abierto = (
        conn.execute(_SQL_DIA_ABIERTO, {"desde": desde, "hasta": hasta})
        .mappings()
        .first()
    )
    return "Provisional" if abierto is not None else "Definitivo"


def fuente_balance_comprobacion(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """CON-01: balance de comprobación reutilizando `libros.balance_comprobacion`."""
    desde: date = filtros["desde"]
    hasta: date = filtros["hasta"]
    nivel = int(filtros.get("nivel") or libros.NIVEL_BALANCE_POR_DEFECTO)
    agencia = agencia_consulta_asientos(
        usuario, _limpiar_agencia(filtros.get("agencia"))
    )

    balance = libros.balance_comprobacion(conn, desde, hasta, agencia, nivel)
    estado = _estado_balance(conn, desde, hasta)
    cuentas = sorted(balance["cuentas"], key=lambda c: c["codigo_cuenta"])
    return [
        {
            "codigo": c["codigo_cuenta"],
            "cuenta": c["nombre_cuenta"],
            "saldoInicial": c["saldo_inicial"],
            "debitos": c["debitos"],
            "creditos": c["creditos"],
            "saldoFinal": c["saldo_final"],
            "estado": estado,
        }
        for c in cuentas
    ]


def _filas_sql(
    conn: Connection, stmt: Any, agencia: str | None
) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(stmt, {"agencia": agencia}).mappings().all()]


def fuente_conciliacion_efectivo(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """CON-02: conciliación de efectivo por custodio y asientos/transacciones huérfanos."""
    agencia = agencia_consulta_asientos(
        usuario, _limpiar_agencia(filtros.get("agencia"))
    )

    contables: dict[tuple[str, str], Decimal] = {}
    for fila in _filas_sql(conn, _SQL_MAYOR_EFECTIVO, agencia):
        clave = (
            str(fila["IdAgencia"] or "").strip(),
            str(fila["CodigoCuenta"]).strip(),
        )
        contables[clave] = _dinero(fila["Contable"])

    detalles: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for b in _filas_sql(conn, _SQL_BOVEDAS, agencia):
        ag = str(b["IdAgencia"] or "").strip()
        detalles.setdefault((ag, "11010505"), []).append(
            {
                "seccion": "Efectivo",
                "agencia": ag,
                "custodio": f"Bóveda {b['CodigoBoveda']}",
                "referencia": f"BOV-{b['IdBoveda']}",
                "contable": None,
                "fisico": _dinero(b["Fisico"]),
                "diferencia": None,
            }
        )
    for j in _filas_sql(conn, _SQL_VENTANILLAS, agencia):
        ag = str(j["IdAgencia"] or "").strip()
        detalles.setdefault((ag, "11010510"), []).append(
            {
                "seccion": "Efectivo",
                "agencia": ag,
                "custodio": f"Usuario {j['IdUsuario']} / Caja {j['IdCajaFisica']}",
                "referencia": f"JOR-{j['IdJornadaCaja']}",
                "contable": None,
                "fisico": _dinero(j["Fisico"]),
                "diferencia": None,
            }
        )
    for a in _filas_sql(conn, _SQL_CAJEROS, agencia):
        ag = str(a["IdAgencia"] or "").strip()
        detalles.setdefault((ag, "11010515"), []).append(
            {
                "seccion": "Efectivo",
                "agencia": ag,
                "custodio": f"ATM {a['CodigoATM']}",
                "referencia": f"ATM-{a['IdATM']}",
                "contable": None,
                "fisico": _dinero(a["Fisico"]),
                "diferencia": None,
            }
        )

    filas: list[dict[str, Any]] = []
    claves = sorted(
        set(contables) | set(detalles),
        key=lambda par: (
            par[0],
            _ORDEN_CLASES.index(par[1]) if par[1] in _ORDEN_CLASES else 99,
            par[1],
        ),
    )
    for ag, codigo in claves:
        contable = contables.get((ag, codigo), _CERO)
        custodios = sorted(
            detalles.get((ag, codigo), []), key=lambda r: str(r["referencia"])
        )
        fisico_total = sum((Decimal(r["fisico"]) for r in custodios), _CERO)
        filas.append(
            {
                "seccion": "Efectivo",
                "agencia": ag,
                "custodio": _CLASES_EFECTIVO.get(codigo, codigo),
                "referencia": codigo,
                "contable": contable,
                "fisico": fisico_total,
                "diferencia": (contable - fisico_total).quantize(_CENTAVO),
            }
        )
        filas.extend(custodios)

    trx_sin_asiento = [
        {
            "seccion": "Transaccion sin asiento",
            "agencia": str(r["IdAgencia"] or "").strip(),
            "custodio": str(r["TipoTransaccion"] or ""),
            "referencia": str(r["NumeroComprobante"] or f"TRX-{r['IdTransaccion']}"),
            "contable": None,
            "fisico": _dinero(r["Monto"]),
            "diferencia": None,
            "_id": int(r["IdTransaccion"]),
        }
        for r in _filas_sql(conn, _SQL_TRANSACCIONES_SIN_ASIENTO, agencia)
    ]
    trx_sin_asiento.sort(key=lambda r: (r["agencia"], r["referencia"], r["_id"]))
    for r in trx_sin_asiento:
        r.pop("_id", None)
    filas.extend(trx_sin_asiento)

    asientos_sin_trx = [
        {
            "seccion": "Asiento sin transaccion",
            "agencia": str(r["IdAgencia"] or "").strip(),
            "custodio": str(r["Origen"] or ""),
            "referencia": str(r["NumeroAsiento"] or f"ASI-{r['IdAsientoContable']}"),
            "contable": _dinero(r["TotalDebito"]),
            "fisico": None,
            "diferencia": None,
            "_id": int(r["IdAsientoContable"]),
        }
        for r in _filas_sql(conn, _SQL_ASIENTOS_SIN_TRANSACCION, agencia)
    ]
    asientos_sin_trx.sort(key=lambda r: (r["agencia"], r["referencia"], r["_id"]))
    for r in asientos_sin_trx:
        r.pop("_id", None)
    filas.extend(asientos_sin_trx)

    return filas


REPORTE_CON_01 = registrar(
    Definicion(
        codigo="CON-01",
        base="cooperativa",
        sql="",
        fuente=fuente_balance_comprobacion,
        columnas=(
            Columna("codigo", "Código", "texto"),
            Columna("cuenta", "Cuenta", "texto"),
            Columna("saldoInicial", "Saldo inicial", "numero"),
            Columna("debitos", "Débitos", "numero", total=True),
            Columna("creditos", "Créditos", "numero", total=True),
            Columna("saldoFinal", "Saldo final", "numero"),
            Columna("estado", "Estado", "texto"),
        ),
        filtros=(
            Filtro("desde", "Desde", "fecha", obligatorio=True),
            Filtro("hasta", "Hasta", "fecha", obligatorio=True),
            Filtro(
                "nivel",
                "Nivel",
                "opcion",
                obligatorio=False,
                opciones=("1", "2", "4", "6"),
            ),
            Filtro("agencia", "Agencia", "texto", obligatorio=False),
        ),
        orden=("codigo",),
        filtro_desde="desde",
        filtro_hasta="hasta",
    )
)

REPORTE_CON_02 = registrar(
    Definicion(
        codigo="CON-02",
        base="cooperativa",
        sql="",
        fuente=fuente_conciliacion_efectivo,
        columnas=(
            Columna("seccion", "Sección", "texto"),
            Columna("agencia", "Agencia", "texto"),
            Columna("custodio", "Custodio", "texto"),
            Columna("referencia", "Referencia", "texto"),
            Columna("contable", "Contable", "numero"),
            Columna("fisico", "Físico", "numero"),
            Columna("diferencia", "Diferencia", "numero"),
        ),
        filtros=(Filtro("agencia", "Agencia", "texto", obligatorio=False),),
        orden=("seccion", "agencia", "referencia", "custodio"),
    )
)
