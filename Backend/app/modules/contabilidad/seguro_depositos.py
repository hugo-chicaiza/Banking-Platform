"""E4-09 (#506) · Contribución al Seguro de Depósitos y depósitos no cubiertos.

Tres piezas:
- `consultar`: el cálculo del mes, solo lectura (GET .../seguro-depositos).
- Precondición del cierre mensual CONTRIBUCION_NO_PAGADA.
- Paso del cierre diario SEGURO_DEPOSITOS: en el último día contable del mes registra
  los asientos con la fecha de ese día. No puede esperar al cierre mensual: para
  entonces todos los días están cerrados y el trigger rechazaría el asiento (56110).

Cálculo del mes (`calcular`), al final del último día contable del mes (fecha de corte):
- Base: saldo de los depósitos sujetos al seguro (ver el repositorio).
- Prima fija y variable: base x tasa anual / 100 / 12, redondeada al centavo. Las tasas
  y la cobertura son parámetros E0-09 con vigencia, sin valor por defecto; los fija la
  Junta y los registra el contador. Sin valor vigente: 409 PARAMETRO_SIN_VALOR.
- No cubiertos: por cliente, la suma de sus depósitos menos la cobertura (si es
  positiva). El exceso se reparte entre las cuentas del cliente en proporción a su
  saldo, y se agrupa por la cuenta contable de no cubiertos de cada subproducto. Cada
  grupo tiene su ajuste contra el saldo contable de esa cuenta antes del mes, y su
  propio asiento (ALTA si sube, BAJA si baja).

Claves de evento (idempotencia de los asientos en `generar_asiento`):
CON_PRIMA_SEGURO_DEPOSITOS:AAAA-MM y CON_DEPOSITOS_NO_CUBIERTOS:AAAA-MM:<cuenta>-<contra>.
"""

from collections.abc import Iterable
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.operador import auditar
from app.modules.contabilidad import cierre_diario, cierre_mensual, cuentas_producto
from app.modules.contabilidad import cierre_mensual_repository as repo_mes
from app.modules.contabilidad import repository as repo_contable
from app.modules.contabilidad import seguro_depositos_repository as repo
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cierre_diario import Resultado
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.parametros import general

PRIMA_FIJA = "SEGURO_DEPOSITOS_PRIMA_FIJA"
PRIMA_VARIABLE = "SEGURO_DEPOSITOS_PRIMA_VARIABLE"
COBERTURA = "SEGURO_DEPOSITOS_COBERTURA"
PARAMETROS = (PRIMA_FIJA, PRIMA_VARIABLE, COBERTURA)
EVENTO_PRIMA = "CON_PRIMA_SEGURO_DEPOSITOS"
EVENTO_NO_CUBIERTOS = "CON_DEPOSITOS_NO_CUBIERTOS"
PLANTILLA_PRIMA = repo.PLANTILLA_PRIMA
PLANTILLA_ALTA = "CON_DEPOSITOS_NO_CUBIERTOS_ALTA"
PLANTILLA_BAJA = "CON_DEPOSITOS_NO_CUBIERTOS_BAJA"
ROL_NO_CUBIERTO = repo.ROL_NO_CUBIERTO
ROL_CONTRA = "CONTRA_DEPOSITO_NO_CUBIERTO"
PASO_CONTRIBUCION = "CONTRIBUCION_NO_PAGADA"
PASO_DIARIO = "SEGURO_DEPOSITOS"
_CENTAVO = Decimal("0.01")


def clave_prima(mes: cierre_mensual.Mes) -> str:
    return f"{EVENTO_PRIMA}:{mes.id}"


def prefijo_no_cubiertos(mes: cierre_mensual.Mes) -> str:
    return f"{EVENTO_NO_CUBIERTOS}:{mes.id}:"


def clave_no_cubiertos(mes: cierre_mensual.Mes, cuenta: int, contra: int) -> str:
    return f"{prefijo_no_cubiertos(mes)}{cuenta}-{contra}"


def mes_de(fecha: date) -> cierre_mensual.Mes:
    return cierre_mensual.Mes(fecha.year, fecha.month)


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


def repartir(total: Decimal, saldos: list[Decimal]) -> list[Decimal]:
    """Reparte `total` (en centavos) en proporción a `saldos`. Los centavos que sobran
    del redondeo van a la cuenta de mayor saldo; la suma es exactamente `total`."""
    suma = sum(saldos, Decimal(0))
    if total <= 0 or suma <= 0:
        return [Decimal("0.00") for _ in saldos]
    partes = [(total * s / suma).quantize(_CENTAVO, ROUND_DOWN) for s in saldos]
    mayor = max(range(len(saldos)), key=lambda i: saldos[i])
    partes[mayor] += total - sum(partes, Decimal(0))
    return partes


def _cuentas_por_subproducto(
    conn: Connection, subproductos: Iterable[int], fecha: date
) -> dict[int, tuple[int, int]]:
    """La pareja (cuenta de no cubiertos, contrapartida) de cada subproducto que tiene
    las dos; los que no, quedan fuera."""
    parejas: dict[int, tuple[int, int]] = {}
    for sub in subproductos:
        try:
            parejas[sub] = (
                cuentas_producto.cuenta_contable(conn, sub, ROL_NO_CUBIERTO, fecha),
                cuentas_producto.cuenta_contable(conn, sub, ROL_CONTRA, fecha),
            )
        except HTTPException as error:
            if error.status_code not in (404, 409, 422):
                raise
    return parejas


def _sin_cuenta(mensaje: str, bloqueos: list[str]) -> HTTPException:
    return problema(409, "NO_CUBIERTOS_SIN_CUENTA", mensaje, bloqueos=bloqueos)


def _no_cubiertos_por_cuenta(
    conn: Connection,
    mes: cierre_mensual.Mes,
    corte: date,
    cuentas: list[dict[str, Any]],
    cobertura: Decimal,
) -> list[dict[str, Any]]:
    """Exceso sobre la cobertura de cada cliente, agrupado por pareja de cuentas
    contables, con el saldo anterior y el ajuste de cada grupo.

    Raises:
        HTTPException 409 NO_CUBIERTOS_SIN_CUENTA (bloqueos: subproductos o cuentas)
    """
    parejas = _cuentas_por_subproducto(conn, repo.subproductos_sujetos(conn), corte)
    usados_sin_cuenta = sorted(
        {c["id_subproducto"] for c in cuentas if c["id_subproducto"] not in parejas}
    )
    if usados_sin_cuenta:
        raise _sin_cuenta(
            "Un subproducto con depósitos no tiene las cuentas de no cubiertos.",
            [f"subproducto {s}" for s in usados_sin_cuenta],
        )
    por_cliente: dict[int, list[dict[str, Any]]] = {}
    for c in cuentas:
        por_cliente.setdefault(c["id_cliente"], []).append(c)
    totales: dict[tuple[int, int], Decimal] = {}
    for propias in por_cliente.values():
        saldo = sum((c["saldo"] for c in propias), Decimal(0))
        exceso = _centavos(max(saldo - cobertura, Decimal(0)))
        partes = repartir(exceso, [c["saldo"] for c in propias])
        for c, parte in zip(propias, partes, strict=True):
            pareja = parejas[c["id_subproducto"]]
            totales[pareja] = totales.get(pareja, Decimal(0)) + parte
    anteriores = repo.saldos_no_cubiertos(conn, mes.desde)
    # Cuentas con saldo de meses anteriores y sin depósitos ahora: bajan a cero
    contra_de = {cuenta: contra for cuenta, contra in parejas.values()}
    for cuenta, saldo in anteriores.items():
        if saldo and all(p[0] != cuenta for p in totales):
            if cuenta not in contra_de:
                raise _sin_cuenta(
                    "Una cuenta de no cubiertos con saldo no tiene contrapartida.",
                    [f"cuenta {cuenta}"],
                )
            totales[(cuenta, contra_de[cuenta])] = Decimal(0)
    vistas: set[int] = set()
    grupos = []
    for (cuenta, contra), total in sorted(totales.items()):
        if cuenta in vistas:
            raise _sin_cuenta(
                "La cuenta de no cubiertos tiene más de una contrapartida.",
                [f"cuenta {cuenta}"],
            )
        vistas.add(cuenta)
        anterior = anteriores.get(cuenta, Decimal(0))
        grupos.append(
            {
                "id_cuenta_no_cubierto": cuenta,
                "id_cuenta_contra": contra,
                "total": total,
                "saldo_anterior": anterior,
                "ajuste": total - anterior,
                "clave": clave_no_cubiertos(mes, cuenta, contra),
            }
        )
    return grupos


def calcular(conn: Connection, mes: cierre_mensual.Mes) -> dict[str, Any]:
    """El cálculo del mes a la fecha de corte, sin escribir nada.

    Raises:
        HTTPException 409 MES_SIN_DIAS_CONTABLES, PARAMETRO_SIN_VALOR,
            NO_CUBIERTOS_SIN_CUENTA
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
    cuentas = repo.depositos_por_cuenta(conn, corte)
    base = sum((c["saldo"] for c in cuentas), Decimal(0))
    saldo_cliente: dict[int, Decimal] = {}
    for c in cuentas:
        saldo_cliente[c["id_cliente"]] = (
            saldo_cliente.get(c["id_cliente"], Decimal(0)) + c["saldo"]
        )
    grupos = _no_cubiertos_por_cuenta(conn, mes, corte, cuentas, cobertura)
    fija = prima_mensual(base, tasas[PRIMA_FIJA])
    variable = prima_mensual(base, tasas[PRIMA_VARIABLE])
    registrados = repo.asientos_del_mes(
        conn, clave_prima(mes), prefijo_no_cubiertos(mes)
    )
    total_no_cubierto = sum((g["total"] for g in grupos), Decimal(0))
    anterior = sum((g["saldo_anterior"] for g in grupos), Decimal(0))
    return {
        "anio": mes.anio,
        "mes": mes.mes,
        "fecha_corte": corte,
        "tasa_prima_fija": tasas[PRIMA_FIJA],
        "tasa_prima_variable": tasas[PRIMA_VARIABLE],
        "cobertura": cobertura,
        "base": base,
        "clientes": len(saldo_cliente),
        "cuentas": len(cuentas),
        "prima_fija": fija,
        "prima_variable": variable,
        "prima_total": fija + variable,
        "clientes_no_cubiertos": sum(
            1 for s in saldo_cliente.values() if s > cobertura
        ),
        "total_no_cubierto": total_no_cubierto,
        "saldo_no_cubierto_anterior": anterior,
        "ajuste_no_cubierto": total_no_cubierto - anterior,
        "no_cubiertos_por_cuenta": [
            {**g, "asiento": registrados.get(g["clave"])} for g in grupos
        ],
        "asiento_prima": registrados.get(clave_prima(mes)),
    }


def consultar(conn: Connection, mes: cierre_mensual.Mes) -> dict[str, Any]:
    """GET .../seguro-depositos: el cálculo del mes, solo lectura.

    Raises:
        HTTPException 404 PERIODO_NO_ENCONTRADO
        HTTPException 409 MES_SIN_DIAS_CONTABLES, PARAMETRO_SIN_VALOR,
            NO_CUBIERTOS_SIN_CUENTA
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


def pendiente_contribucion(movimientos: list[dict[str, Any]], desde: date) -> Decimal:
    """Contribución de meses anteriores sin pagar al terminar el mes.

    Lo acreditado antes del mes (las primas de meses anteriores) menos todo lo debitado
    hasta el fin del mes (los pagos). La prima del propio mes, registrada en su último
    día contable, no cuenta: se paga el mes siguiente.
    """
    creditos = sum(
        (
            m["monto"]
            for m in movimientos
            if m["tipo"] == "CREDITO" and m["fecha"] < desde
        ),
        Decimal(0),
    )
    debitos = sum(
        (m["monto"] for m in movimientos if m["tipo"] == "DEBITO"), Decimal(0)
    )
    return creditos - debitos


def _contribucion_no_pagada(conn: Connection, mes: cierre_mensual.Mes) -> Resultado:
    """La contribución de meses anteriores debe estar pagada al terminar el mes."""
    movimientos = repo.movimientos_contribucion(conn, mes.hasta)
    if movimientos is None:
        return Resultado(
            "NO_DISPONIBLE",
            None,
            "No hay plantilla aprobada de la prima del Seguro de Depósitos.",
        )
    pendiente = pendiente_contribucion(movimientos, mes.desde)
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


# ---------------------------------------------------------------------------
# Paso del cierre diario: asientos del último día contable del mes
# ---------------------------------------------------------------------------


def _es_ultimo_dia(conn: Connection, dia: cierre_diario.Dia) -> bool:
    mes = mes_de(dia.fecha)
    return repo.ultimo_dia_contable(conn, mes.desde, mes.hasta) == dia.fecha


def _plantillas_faltantes(
    conn: Connection, calculo: dict[str, Any], fecha: date
) -> list[str]:
    necesarias = set()
    if calculo["prima_total"] > 0:
        necesarias.add(PLANTILLA_PRIMA)
    for g in calculo["no_cubiertos_por_cuenta"]:
        if g["ajuste"] > 0:
            necesarias.add(PLANTILLA_ALTA)
        elif g["ajuste"] < 0:
            necesarias.add(PLANTILLA_BAJA)
    faltan = []
    for codigo in sorted(necesarias):
        plantilla = repo_contable.obtener_plantilla(conn, codigo, fecha)
        if plantilla is None or not plantilla["Estado"]:
            faltan.append(codigo)
    return faltan


def _verificar_dia(conn: Connection, dia: cierre_diario.Dia) -> Resultado:
    """Vista previa del paso: lo que registrará al cerrar el día, o por qué no puede.

    FALLIDO bloquea el cierre del día: sin parámetros, cuentas o plantillas el día no
    se cierra, porque después ya no se podría registrar el asiento con su fecha."""
    if not _es_ultimo_dia(conn, dia):
        return Resultado("OK", 0, "No es el último día contable del mes.")
    try:
        calculo = calcular(conn, mes_de(dia.fecha))
    except HTTPException as error:
        if error.status_code != 409 or not isinstance(error.detail, dict):
            raise
        cuerpo = cast(dict[str, Any], error.detail)
        bloqueos = [str(b) for b in cuerpo.get("bloqueos") or []]
        detalle = str(cuerpo["message"])
        if bloqueos:
            detalle += " (" + ", ".join(bloqueos) + ")"
        return Resultado("FALLIDO", len(bloqueos) or 1, detalle)
    faltan = _plantillas_faltantes(conn, calculo, dia.fecha)
    if faltan:
        return Resultado(
            "FALLIDO",
            len(faltan),
            "No hay plantilla vigente del Seguro de Depósitos ("
            + ", ".join(faltan)
            + ").",
        )
    asientos = sum(1 for g in calculo["no_cubiertos_por_cuenta"] if g["ajuste"])
    asientos += 1 if calculo["prima_total"] > 0 else 0
    return Resultado(
        "OK",
        asientos,
        f"Al cerrar se registran la prima del mes ({calculo['prima_total']}) y el "
        f"ajuste de no cubiertos ({calculo['ajuste_no_cubierto']}).",
    )


def _asiento(conn: Connection, operacion: OperacionContable) -> int:
    try:
        return generar_asiento(conn, operacion)
    except ErrorContable as error:
        raise problema(
            409,
            "SEGURO_DEPOSITOS_RECHAZADO",
            "El motor contable rechazó un asiento del Seguro de Depósitos.",
        ) from error


def _aplicar_dia(
    conn: Connection, dia: cierre_diario.Dia, contexto: cierre_diario.ContextoCierre
) -> None:
    """Registra la prima y los ajustes de no cubiertos del mes con la fecha del día.

    Corre dentro de la transacción del cierre diario, después de las verificaciones
    (que ya fallaron si faltan parámetros, cuentas o plantillas). Si algo falla aquí,
    el día no se cierra y no queda ningún asiento."""
    if not _es_ultimo_dia(conn, dia):
        return
    mes = mes_de(dia.fecha)
    calculo = calcular(conn, mes)
    agencia = repo.agencia_matriz(conn)
    if agencia is None:
        raise problema(
            409, "AGENCIA_MATRIZ_REQUERIDA", "No hay una agencia matriz activa."
        )
    ahora = ahora_ecuador()
    operaciones: list[OperacionContable] = []
    if calculo["prima_total"] > 0:
        operaciones.append(
            OperacionContable(
                PLANTILLA_PRIMA,
                clave_prima(mes),
                agencia,
                dia.id_fecha_contable,
                contexto.actor,
                ahora,
                {
                    "PRIMA_FIJA": calculo["prima_fija"],
                    "PRIMA_VARIABLE": calculo["prima_variable"],
                },
            )
        )
    for g in calculo["no_cubiertos_por_cuenta"]:
        if g["ajuste"]:
            operaciones.append(
                OperacionContable(
                    PLANTILLA_ALTA if g["ajuste"] > 0 else PLANTILLA_BAJA,
                    g["clave"],
                    agencia,
                    dia.id_fecha_contable,
                    contexto.actor,
                    ahora,
                    {"DIFERENCIA": abs(g["ajuste"])},
                    cuentas_por_rol={
                        ("PRODUCTO", ROL_NO_CUBIERTO): g["id_cuenta_no_cubierto"],
                        ("PRODUCTO", ROL_CONTRA): g["id_cuenta_contra"],
                    },
                )
            )
    if not operaciones:
        return  # Sin depósitos ni cambios en no cubiertos: no hay asiento que hacer
    with auditar(
        EVENTO_PRIMA,
        "Contabilidad.AsientoContable",
        contexto.usuario,
        contexto.ip,
        f"mes={mes.id} fecha={dia.fecha.isoformat()}",
    ) as auditado:
        ids = [_asiento(conn, op) for op in operaciones]
        auditado.id_registro = ",".join(str(i) for i in ids)
        auditado.detalle = (
            f"base={calculo['base']} prima={calculo['prima_total']}"
            f" ajuste={calculo['ajuste_no_cubierto']}"
        )
        auditado.confirmar(
            conn,
            cambios={
                "primaFija": str(calculo["prima_fija"]),
                "primaVariable": str(calculo["prima_variable"]),
                "ajusteNoCubierto": str(calculo["ajuste_no_cubierto"]),
            },
        )


PASO_DIA = cierre_diario.Paso(
    PASO_DIARIO,
    "Seguro de Depósitos del mes",
    _verificar_dia,
    _aplicar_dia,
)


def registrar() -> None:
    """Agrega la precondición al cierre mensual y el paso al cierre diario, una vez."""
    if all(p.codigo != PASO_CONTRIBUCION for p in cierre_mensual.PASOS):
        cierre_mensual.registrar_paso(PASO)
    if all(p.codigo != PASO_DIARIO for p in cierre_diario.PASOS):
        cierre_diario.registrar_paso(PASO_DIA)


registrar()
