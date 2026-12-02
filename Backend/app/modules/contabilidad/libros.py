"""E4-02 (#453, #454) · Libro mayor por cuenta y balance de comprobación.

Saldos calculados desde los movimientos (asientos CONTABILIZADO y REVERSADO), no desde
CuentasContables.Saldo: así se obtienen a cualquier fecha.

- Signo: deudora = débitos − créditos; acreedora = créditos − débitos.
- Mayor: la cuenta y todas sus descendientes, con el signo de la cuenta pedida.
  Saldo inicial = todo lo anterior a fechaDesde; saldo acumulado por línea calculado
  antes de paginar.
- Balance: cada movimiento se asigna al ancestro de nivel `nivel` (o a la cuenta, si
  es de ese nivel o menos). La ecuación contable se calcula por elemento con débitos y
  créditos crudos (1 activo y 4 gastos deudores; 2 pasivo, 3 patrimonio y 5 ingresos
  acreedores), sin depender de la naturaleza registrada en cada cuenta.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad import libros_repository as repo

# Tope de días por consulta (decisión del equipo; CON_RANGO_MAX_DIAS de E4-02 aún no
# existe como parámetro)
MAX_DIAS_MAYOR = 93
MAX_DIAS_BALANCE = 366
NIVELES_BALANCE = (1, 2, 4, 6)
NIVEL_BALANCE_POR_DEFECTO = 6
_CERO = Decimal("0.00")


def validar_rango(
    desde: date | None, hasta: date | None, maximo: int
) -> tuple[date, date]:
    """400 RANGO_REQUERIDO, RANGO_INVALIDO o RANGO_EXCEDIDO (criterio 1 de E4-02)."""
    if desde is None or hasta is None:
        raise problema(
            400, "RANGO_REQUERIDO", "Indique el rango de fechas (desde y hasta)."
        )
    if hasta < desde:
        raise problema(
            400, "RANGO_INVALIDO", "La fecha final no puede ser anterior a la inicial."
        )
    if (hasta - desde).days + 1 > maximo:
        raise problema(
            400, "RANGO_EXCEDIDO", f"El rango no puede superar {maximo} días."
        )
    return desde, hasta


def _factor(naturaleza: str) -> int:
    """+1 si la cuenta es deudora (débitos suman), −1 si es acreedora."""
    return -1 if naturaleza.upper() == "ACREEDORA" else 1


def _dinero(valor: Any) -> Decimal:
    return Decimal(valor or 0).quantize(Decimal("0.01"))


def mayor(
    conn: Connection,
    id_cuenta: int,
    desde: date,
    hasta: date,
    agencia: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Libro mayor de una cuenta en el rango (si es de grupo, con sus descendientes).

    Raises:
        HTTPException 404 CUENTA_NO_ENCONTRADA
    """
    cuenta = repo.cuenta(conn, id_cuenta)
    if cuenta is None:
        raise problema(404, "CUENTA_NO_ENCONTRADA", "La cuenta contable no existe.")
    factor = _factor(cuenta["naturaleza"])
    resumen = repo.resumen_mayor(conn, id_cuenta, desde, hasta, agencia)
    neto_antes = _dinero(resumen["debitos_antes"]) - _dinero(resumen["creditos_antes"])
    debitos = _dinero(resumen["debitos"])
    creditos = _dinero(resumen["creditos"])
    saldo_inicial = factor * neto_antes
    saldo_final = saldo_inicial + factor * (debitos - creditos)
    filas = repo.movimientos_mayor(
        conn, id_cuenta, desde, hasta, agencia, (page - 1) * page_size, page_size
    )
    movimientos = [
        {
            "fecha_asiento": f["fecha_asiento"],
            "id_asiento_contable": f["id_asiento_contable"],
            "numero_asiento": f["numero_asiento"],
            "concepto": f["concepto"],
            "codigo_cuenta": f["codigo_cuenta"],
            "tipo_movimiento": f["tipo_movimiento"],
            "monto": _dinero(f["monto"]),
            "saldo_acumulado": saldo_inicial + factor * _dinero(f["acumulado"]),
            "id_agencia": f["id_agencia"],
        }
        for f in filas
    ]
    return {
        "id_cuenta_contable": cuenta["id_cuenta_contable"],
        "codigo_cuenta": cuenta["codigo_cuenta"],
        "nombre_cuenta": cuenta["nombre_cuenta"],
        "naturaleza": cuenta["naturaleza"],
        "es_grupo": bool(cuenta["es_grupo"]),
        "fecha_desde": desde,
        "fecha_hasta": hasta,
        "id_agencia": agencia,
        "saldo_inicial": saldo_inicial,
        "total_debito": debitos,
        "total_credito": creditos,
        "saldo_final": saldo_final,
        "page": page,
        "page_size": page_size,
        "total": int(resumen["total"] or 0),
        "movimientos": movimientos,
    }


def balance_comprobacion(
    conn: Connection, desde: date, hasta: date, agencia: str | None, nivel: int
) -> dict[str, Any]:
    """Balance de comprobación por cuenta al nivel pedido y la ecuación contable."""
    cuentas = []
    debitos_total = creditos_total = _CERO
    # Débitos − créditos acumulados al cierre del rango, por elemento (primer dígito)
    neto_elemento: dict[str, Decimal] = {}
    for fila in repo.balance(conn, desde, hasta, agencia, nivel):
        factor = _factor(fila["naturaleza"])
        neto_antes = _dinero(fila["debitos_antes"]) - _dinero(fila["creditos_antes"])
        debitos = _dinero(fila["debitos"])
        creditos = _dinero(fila["creditos"])
        saldo_inicial = factor * neto_antes
        cuentas.append(
            {
                "id_cuenta_contable": fila["id_cuenta_contable"],
                "codigo_cuenta": fila["codigo_cuenta"],
                "nombre_cuenta": fila["nombre_cuenta"],
                "naturaleza": fila["naturaleza"],
                "nivel": int(fila["nivel"]),
                "saldo_inicial": saldo_inicial,
                "debitos": debitos,
                "creditos": creditos,
                "saldo_final": saldo_inicial + factor * (debitos - creditos),
            }
        )
        debitos_total += debitos
        creditos_total += creditos
        elemento = fila["codigo_cuenta"][:1]
        neto_elemento[elemento] = (
            neto_elemento.get(elemento, _CERO) + neto_antes + debitos - creditos
        )
    activo = neto_elemento.get("1", _CERO)
    pasivo = -neto_elemento.get("2", _CERO)
    patrimonio = -neto_elemento.get("3", _CERO)
    gastos = neto_elemento.get("4", _CERO)
    ingresos = -neto_elemento.get("5", _CERO)
    resultado = ingresos - gastos
    return {
        "fecha_desde": desde,
        "fecha_hasta": hasta,
        "id_agencia": agencia,
        "nivel": nivel,
        "cuentas": cuentas,
        "totales": {
            "debitos": debitos_total,
            "creditos": creditos_total,
            "activo": activo,
            "pasivo": pasivo,
            "patrimonio": patrimonio,
            "ingresos": ingresos,
            "gastos": gastos,
            "resultado": resultado,
            "cuadra": debitos_total == creditos_total
            and activo == pasivo + patrimonio + resultado,
        },
    }
