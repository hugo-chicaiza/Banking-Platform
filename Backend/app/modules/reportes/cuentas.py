"""Reportes de cuentas CTA-01 y CTA-02 (E8-06)."""

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.cuentas import enmascarar_cuenta
from app.core.security.operador import agencia_de_lectura_de_cuentas
from app.modules.cuentas import service as cuentas_service
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar

_CENTAVO = Decimal("0.01")
_CERO = Decimal("0.00")

_SQL_MOVIMIENTOS_PERIODO = text(
    """
    SELECT m.IdMovimiento,
           f.Fecha AS FechaContable,
           t.NumeroComprobante,
           t.TipoTransaccion,
           m.TipoMovimiento,
           m.Monto,
           m.SaldoAnterior,
           m.SaldoPosterior
    FROM Cuentas.MovimientoTransaccion AS m
    JOIN Transacciones.Transaccion AS t
      ON t.IdTransaccion = m.IdTransaccion
    JOIN Contabilidad.FechaContable AS f
      ON f.IdFechaContable = m.IdFechaContable
    WHERE m.IdCuenta = :id_cuenta
      AND f.Fecha >= :desde
      AND f.Fecha <= :hasta
    ORDER BY f.Fecha ASC, m.FechaHoraSistema ASC, m.IdMovimiento ASC
    """
)

_SQL_SALDO_ANTERIOR = text(
    """
    SELECT TOP (1) m.SaldoPosterior AS Saldo
    FROM Cuentas.MovimientoTransaccion AS m
    JOIN Contabilidad.FechaContable AS f
      ON f.IdFechaContable = m.IdFechaContable
    WHERE m.IdCuenta = :id_cuenta
      AND f.Fecha < :desde
    ORDER BY f.Fecha DESC, m.FechaHoraSistema DESC, m.IdMovimiento DESC
    """
)

_SQL_RETENCIONES_VIGENTES = text(
    """
    SELECT r.IdRetencion,
           r.TipoRetencion,
           r.Monto,
           r.Motivo,
           r.DocumentoReferencia,
           r.FechaInicio
    FROM Cuentas.Retencion AS r
    WHERE r.IdCuenta = :id_cuenta
      AND r.Estado = 'Activa'
      AND r.FechaInicio <= :hoy
      AND (r.FechaFin IS NULL OR r.FechaFin >= :hoy)
    ORDER BY r.FechaInicio ASC, r.IdRetencion ASC
    """
)

# Criterio de inactividad compartido con app/modules/cuentas/inactividad.py:
# COALESCE(FechaUltimoMovimientoCliente, FechaActivacion, FechaApertura) y última Reactivacion.
_SQL_CUENTAS_INMOVILIZADAS = text(
    """
    SELECT c.IdCuenta,
           c.NumeroCuenta,
           RTRIM(c.IdAgencia) AS IdAgencia,
           c.Saldo,
           cl.Identificacion,
           NULLIF(
               TRIM(
                   COALESCE(
                       NULLIF(TRIM(cl.RazonSocial), ''),
                       CONCAT_WS(' ', cl.Nombres, cl.Apellidos)
                   )
               ),
               ''
           ) AS Cliente,
           CAST(
               COALESCE(
                   c.FechaUltimoMovimientoCliente,
                   c.FechaActivacion,
                   c.FechaApertura
               ) AS date
           ) AS FechaBase,
           CAST(reactivacion.FechaEvento AS date) AS FechaReactivacion,
           COALESCE(judicial.MontoJudicial, 0) AS MontoJudicial
    FROM Cuentas.Cuenta AS c
    JOIN Clientes.Cliente AS cl
      ON cl.IdCliente = c.IdCliente
    OUTER APPLY (
        SELECT TOP (1) e.FechaEvento
        FROM Cuentas.CuentaEvento AS e
        WHERE e.IdCuenta = c.IdCuenta
          AND e.TipoEvento = 'Reactivacion'
          AND CAST(e.FechaEvento AS date) <= :corte
        ORDER BY e.FechaEvento DESC, e.IdCuentaEvento DESC
    ) AS reactivacion
    OUTER APPLY (
        SELECT SUM(r.Monto) AS MontoJudicial
        FROM Cuentas.Retencion AS r
        WHERE r.IdCuenta = c.IdCuenta
          AND r.Estado = 'Activa'
          AND r.TipoRetencion = 'OrdenJudicial'
          AND r.FechaInicio <= :corte
          AND (r.FechaFin IS NULL OR r.FechaFin >= :corte)
    ) AS judicial
    WHERE c.Estado IN ('Activa', 'Inactiva', 'Bloqueada')
      AND c.Saldo > 0
    ORDER BY RTRIM(c.IdAgencia) ASC, c.IdCuenta ASC
    """
)


def _dinero(valor: Any) -> Decimal:
    return Decimal(str(valor or 0)).quantize(_CENTAVO)


def _parametro_positivo(conn: Connection, clave: str, corte: date) -> Decimal:
    try:
        valor = general.valor(conn, clave, corte)
    except HTTPException as exc:
        if exc.status_code in (404, 422):
            raise problema(
                503,
                "PARAMETRO_INVALIDO",
                f"El parámetro {clave} no tiene un valor vigente para la fecha de corte.",
            ) from None
        raise
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        raise problema(
            503,
            "PARAMETRO_INVALIDO",
            f"El parámetro {clave} tiene un tipo inválido.",
        )
    numero = Decimal(str(valor))
    if numero <= 0:
        raise problema(
            503,
            "PARAMETRO_INVALIDO",
            f"El parámetro {clave} debe ser mayor que cero.",
        )
    return numero


def _restar_anios(fecha: date, anios: int) -> date:
    try:
        return fecha.replace(year=fecha.year - anios)
    except ValueError:
        return fecha.replace(year=fecha.year - anios, day=28)


def _anios_completos(desde: date, hasta: date) -> int:
    anios = hasta.year - desde.year
    if (hasta.month, hasta.day) < (desde.month, desde.day):
        anios -= 1
    return max(anios, 0)


def fuente_estado_cuenta(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    """CTA-01: estado de cuenta con saldo inicial, movimientos, saldo final y retenciones."""
    id_cuenta = int(filtros["cuenta"])
    desde: date = filtros["desde"]
    hasta: date = filtros["hasta"]
    agencia = agencia_de_lectura_de_cuentas(usuario, None)
    cuenta = cuentas_service.obtener_cuenta(conn, id_cuenta, agencia=agencia)

    movimientos = [
        dict(fila)
        for fila in conn.execute(
            _SQL_MOVIMIENTOS_PERIODO,
            {"id_cuenta": id_cuenta, "desde": desde, "hasta": hasta},
        )
        .mappings()
        .all()
    ]

    if movimientos:
        saldo_inicial = _dinero(movimientos[0]["SaldoAnterior"])
    else:
        previo = (
            conn.execute(
                _SQL_SALDO_ANTERIOR,
                {"id_cuenta": id_cuenta, "desde": desde},
            )
            .mappings()
            .first()
        )
        saldo_inicial = _dinero(previo["Saldo"]) if previo is not None else _CERO

    titular = getattr(cuenta, "titular", None)
    desc_inicial = f"Saldo inicial · Cuenta {enmascarar_cuenta(cuenta.numero_cuenta)}"
    if titular:
        desc_inicial = f"{desc_inicial} · {titular}"

    filas: list[dict[str, Any]] = [
        {
            "fecha": desde,
            "comprobante": None,
            "descripcion": desc_inicial,
            "debito": None,
            "credito": None,
            "saldo": saldo_inicial,
        }
    ]

    total_debitos = _CERO
    total_creditos = _CERO
    for mov in movimientos:
        monto = _dinero(mov["Monto"])
        es_debito = mov["TipoMovimiento"] == "D"
        debito = monto if es_debito else _CERO
        credito = _CERO if es_debito else monto
        total_debitos += debito
        total_creditos += credito
        filas.append(
            {
                "fecha": mov["FechaContable"],
                "comprobante": mov["NumeroComprobante"],
                "descripcion": str(mov["TipoTransaccion"] or ""),
                "debito": debito,
                "credito": credito,
                "saldo": _dinero(mov["SaldoPosterior"]),
            }
        )

    saldo_final = (saldo_inicial + total_creditos - total_debitos).quantize(_CENTAVO)
    filas.append(
        {
            "fecha": hasta,
            "comprobante": None,
            "descripcion": "Saldo final",
            "debito": None,
            "credito": None,
            "saldo": saldo_final,
        }
    )

    fecha_hoy = hoy()
    retenciones = (
        conn.execute(
            _SQL_RETENCIONES_VIGENTES,
            {"id_cuenta": id_cuenta, "hoy": fecha_hoy},
        )
        .mappings()
        .all()
    )
    for ret in retenciones:
        tipo = str(ret["TipoRetencion"] or "")
        motivo = str(ret["Motivo"] or "").strip()
        desc = (
            f"Retencion vigente - {tipo}: {motivo}"
            if motivo
            else f"Retencion vigente - {tipo}"
        )
        filas.append(
            {
                "fecha": ret["FechaInicio"],
                "comprobante": ret["DocumentoReferencia"],
                "descripcion": desc,
                "debito": None,
                "credito": None,
                "saldo": _dinero(ret["Monto"]),
            }
        )
    return filas


def fuente_saldos_inmovilizados(
    conn: Connection, filtros: dict[str, Any], _usuario: Usuario
) -> list[dict[str, Any]]:
    """CTA-02: cuentas sin movimientos de cliente según tramos de años y porcentaje del SBU."""
    corte: date = filtros["corte"]
    anios_bajo = int(_parametro_positivo(conn, "CTA_INMOVILIZADA_ANIOS_BAJO", corte))
    anios_alto = int(_parametro_positivo(conn, "CTA_INMOVILIZADA_ANIOS_ALTO", corte))
    porcentaje_sbu = _parametro_positivo(conn, "CTA_INMOVILIZADA_PORCENTAJE_SBU", corte)
    sbu_valor = _parametro_positivo(conn, "SBU_VALOR", corte)

    umbral_bajo = (sbu_valor * porcentaje_sbu / Decimal(100)).quantize(_CENTAVO)
    limite_bajo = _restar_anios(corte, anios_bajo)
    limite_alto = _restar_anios(corte, anios_alto)

    filas_bd = (
        conn.execute(_SQL_CUENTAS_INMOVILIZADAS, {"corte": corte}).mappings().all()
    )
    resultado: list[dict[str, Any]] = []
    for fila in filas_bd:
        saldo_neto = (_dinero(fila["Saldo"]) - _dinero(fila["MontoJudicial"])).quantize(
            _CENTAVO
        )
        if saldo_neto <= _CERO:
            continue

        fecha_base: date | None = fila["FechaBase"]
        fecha_react: date | None = fila["FechaReactivacion"]
        if fecha_base is None and fecha_react is None:
            continue
        if fecha_base is not None and fecha_react is not None:
            ultimo = max(fecha_base, fecha_react)
        else:
            ultimo = fecha_base if fecha_base is not None else fecha_react
        if ultimo is None:
            continue

        if saldo_neto <= umbral_bajo:
            if not (ultimo < limite_bajo):
                continue
            tramo = f"Más de {anios_bajo} años (<= {porcentaje_sbu}% SBU)"
        else:
            if not (ultimo < limite_alto):
                continue
            tramo = f"Más de {anios_alto} años (> {porcentaje_sbu}% SBU)"

        resultado.append(
            {
                "cuenta": enmascarar_cuenta(str(fila["NumeroCuenta"])),
                "cliente": str(fila["Cliente"] or ""),
                "identificacion": fila["Identificacion"],
                "agencia": str(fila["IdAgencia"] or "").strip(),
                "ultimoMovimiento": ultimo,
                "aniosSinMovimiento": _anios_completos(ultimo, corte),
                "saldo": saldo_neto,
                "tramo": tramo,
            }
        )

    resultado.sort(key=lambda r: (r["agencia"], r["ultimoMovimiento"], r["cuenta"]))
    return resultado


REPORTE_CTA_01 = registrar(
    Definicion(
        codigo="CTA-01",
        base="cooperativa",
        sql="",
        fuente=fuente_estado_cuenta,
        columnas=(
            Columna("fecha", "Fecha", "fecha"),
            Columna("comprobante", "Comprobante", "texto"),
            Columna("descripcion", "Descripción", "texto"),
            Columna("debito", "Débito", "numero", total=True),
            Columna("credito", "Crédito", "numero", total=True),
            Columna("saldo", "Saldo", "numero"),
        ),
        filtros=(
            Filtro("cuenta", "Cuenta", "entero", obligatorio=True),
            Filtro("desde", "Desde", "fecha", obligatorio=True),
            Filtro("hasta", "Hasta", "fecha", obligatorio=True),
        ),
        orden=("fecha", "comprobante", "descripcion"),
        filtro_desde="desde",
        filtro_hasta="hasta",
    )
)

REPORTE_CTA_02 = registrar(
    Definicion(
        codigo="CTA-02",
        base="cooperativa",
        sql="",
        fuente=fuente_saldos_inmovilizados,
        columnas=(
            Columna("cuenta", "Cuenta", "texto"),
            Columna("cliente", "Cliente", "texto"),
            Columna(
                "identificacion",
                "Identificación",
                "texto",
                sensible="documento",
            ),
            Columna("agencia", "Agencia", "texto"),
            Columna("ultimoMovimiento", "Último movimiento", "fecha"),
            Columna("aniosSinMovimiento", "Años sin movimiento", "numero"),
            Columna("saldo", "Saldo", "numero", total=True),
            Columna("tramo", "Tramo", "texto"),
        ),
        filtros=(Filtro("corte", "Fecha de corte", "fecha", obligatorio=True),),
        orden=("agencia", "ultimoMovimiento", "cuenta"),
        columna_agencia="agencia",
    )
)
