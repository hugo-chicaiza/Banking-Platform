"""E4-09 (#506) · Contribución al Seguro de Depósitos y depósitos no cubiertos.

Este módulo trae, por ahora, la consulta del cálculo del mes y la precondición del
cierre mensual. Los asientos (pieza 5) los registrará un paso del cierre diario del
último día contable del mes, con la fecha de ese día: al aprobar el cierre mensual
todos los días ya están cerrados y el trigger rechazaría el asiento (56110).

Cálculo del mes (`calcular`), al final del último día contable del mes (fecha de corte):
- Base: saldo de los depósitos sujetos al seguro (ver el repositorio).
- Prima fija y variable: base x tasa anual / 100 / 12, redondeada al centavo. Las tasas
  y la cobertura son parámetros E0-09 con vigencia, sin valor por defecto; los fija la
  Junta y los registra el contador. Sin valor vigente: 409 PARAMETRO_SIN_VALOR.
- No cubiertos: por cliente, la suma de sus depósitos menos la cobertura (si es
  positiva). El ajuste es la diferencia contra el saldo contable de las cuentas de no
  cubiertos antes del mes.

Claves de evento (idempotencia de los asientos en `generar_asiento`):
CON_PRIMA_SEGURO_DEPOSITOS:AAAA-MM y CON_DEPOSITOS_NO_CUBIERTOS:AAAA-MM.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad import cierre_mensual
from app.modules.contabilidad import cierre_mensual_repository as repo_mes
from app.modules.contabilidad import seguro_depositos_repository as repo
from app.modules.contabilidad.cierre_diario import Resultado
from app.modules.parametros import general

PRIMA_FIJA = "SEGURO_DEPOSITOS_PRIMA_FIJA"
PRIMA_VARIABLE = "SEGURO_DEPOSITOS_PRIMA_VARIABLE"
COBERTURA = "SEGURO_DEPOSITOS_COBERTURA"
PARAMETROS = (PRIMA_FIJA, PRIMA_VARIABLE, COBERTURA)
EVENTO_PRIMA = "CON_PRIMA_SEGURO_DEPOSITOS"
EVENTO_NO_CUBIERTOS = "CON_DEPOSITOS_NO_CUBIERTOS"
PASO_CONTRIBUCION = "CONTRIBUCION_NO_PAGADA"
_CENTAVO = Decimal("0.01")


def clave_prima(mes: cierre_mensual.Mes) -> str:
    return f"{EVENTO_PRIMA}:{mes.id}"


def clave_no_cubiertos(mes: cierre_mensual.Mes) -> str:
    return f"{EVENTO_NO_CUBIERTOS}:{mes.id}"


def _centavos(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVO, rounding=ROUND_HALF_UP)


def prima_mensual(base: Decimal, tasa_anual: Decimal) -> Decimal:
    """La doceava parte de la tasa anual (en porcentaje) sobre la base."""
    return _centavos(base * tasa_anual / Decimal(100) / Decimal(12))


def parametros_vigentes(conn: Connection, fecha: Any) -> dict[str, Decimal]:
    """Tasas y cobertura vigentes a `fecha`. Si falta alguno: 409 PARAMETRO_SIN_VALOR
    con la lista de claves sin valor."""
    valores: dict[str, Decimal] = {}
    faltan: list[str] = []
    for clave in PARAMETROS:
        try:
            valor = general.valor(conn, clave, fecha)
        except HTTPException as error:
            if error.status_code not in (404, 422):
                raise
            faltan.append(clave)
            continue
        if not isinstance(valor, Decimal):
            faltan.append(clave)
            continue
        valores[clave] = valor
    if faltan:
        raise problema(
            409,
            "PARAMETRO_SIN_VALOR",
            "Falta el valor vigente de un parámetro del Seguro de Depósitos.",
            bloqueos=faltan,
        )
    return valores


def calcular(conn: Connection, mes: cierre_mensual.Mes) -> dict[str, Any]:
    """El cálculo del mes a la fecha de corte, sin escribir nada.

    Raises:
        HTTPException 409 MES_SIN_DIAS_CONTABLES, PARAMETRO_SIN_VALOR
    """
    corte = repo.ultimo_dia_contable(conn, mes.desde, mes.hasta)
    if corte is None:
        raise problema(
            409,
            "MES_SIN_DIAS_CONTABLES",
            "El calendario no tiene días contables en el mes.",
        )
    tasas = parametros_vigentes(conn, corte)
    cobertura = tasas[COBERTURA]
    clientes = repo.depositos_por_cliente(conn, corte)
    base = sum((c["saldo"] for c in clientes), Decimal(0))
    no_cubiertos = [max(c["saldo"] - cobertura, Decimal(0)) for c in clientes]
    total_no_cubierto = sum(no_cubiertos, Decimal(0))
    saldo_anterior = repo.saldo_no_cubiertos(conn, mes.desde)
    fija = prima_mensual(base, tasas[PRIMA_FIJA])
    variable = prima_mensual(base, tasas[PRIMA_VARIABLE])
    registrados = repo.asientos_por_clave(
        conn, clave_prima(mes), clave_no_cubiertos(mes)
    )
    return {
        "anio": mes.anio,
        "mes": mes.mes,
        "fecha_corte": corte,
        "tasa_prima_fija": tasas[PRIMA_FIJA],
        "tasa_prima_variable": tasas[PRIMA_VARIABLE],
        "cobertura": cobertura,
        "base": base,
        "clientes": len(clientes),
        "cuentas": sum(c["cuentas"] for c in clientes),
        "prima_fija": fija,
        "prima_variable": variable,
        "prima_total": fija + variable,
        "clientes_no_cubiertos": sum(1 for n in no_cubiertos if n > 0),
        "total_no_cubierto": total_no_cubierto,
        "saldo_no_cubierto_anterior": saldo_anterior,
        "ajuste_no_cubierto": total_no_cubierto - saldo_anterior,
        "asiento_prima": registrados.get(clave_prima(mes)),
        "asiento_no_cubiertos": registrados.get(clave_no_cubiertos(mes)),
    }


def consultar(conn: Connection, mes: cierre_mensual.Mes) -> dict[str, Any]:
    """GET .../seguro-depositos: el cálculo del mes, solo lectura.

    Raises:
        HTTPException 404 PERIODO_NO_ENCONTRADO
        HTTPException 409 MES_SIN_DIAS_CONTABLES, PARAMETRO_SIN_VALOR
    """
    with conn.begin():
        if repo_mes.periodo(conn, mes.anio, mes.mes) is None:
            raise problema(
                404,
                "PERIODO_NO_ENCONTRADO",
                "El período contable no está registrado.",
            )
        return calcular(conn, mes)


# ---------------------------------------------------------------------------
# Precondición del cierre mensual (criterio 4)
# ---------------------------------------------------------------------------


def _contribucion_no_pagada(conn: Connection, mes: cierre_mensual.Mes) -> Resultado:
    """La contribución de meses anteriores debe estar pagada al terminar el mes."""
    pendiente = repo.contribucion_pendiente(conn, mes.desde, mes.hasta)
    if pendiente is None:
        return Resultado(
            "NO_DISPONIBLE",
            None,
            "No hay plantilla vigente de la prima del Seguro de Depósitos.",
        )
    if pendiente <= 0:
        return Resultado("OK", 0, "La contribución al Seguro de Depósitos está pagada.")
    return Resultado(
        "FALLIDO",
        1,
        f"Contribución al Seguro de Depósitos de meses anteriores sin pagar: "
        f"{_centavos(pendiente)}.",
    )


PASO = cierre_mensual.PasoMes(
    PASO_CONTRIBUCION,
    "Contribución al Seguro de Depósitos pagada",
    _contribucion_no_pagada,
)


def registrar() -> None:
    """Agrega la precondición al cierre mensual una sola vez."""
    if all(p.codigo != PASO_CONTRIBUCION for p in cierre_mensual.PASOS):
        cierre_mensual.registrar_paso(PASO)


registrar()
