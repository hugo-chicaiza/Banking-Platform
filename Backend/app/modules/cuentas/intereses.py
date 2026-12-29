"""E6-13: devengo diario y capitalización de intereses de ahorro."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.security.operador import encolar_evento
from app.modules.contabilidad import cierre_diario
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.service import (
    ahora_ecuador,
    obtener_fecha_contable_actual,
)
from app.modules.cuentas import intereses_pago as pago
from app.modules.cuentas import intereses_repository as repo
from app.modules.parametros import calendario
from app.modules.productos.repository import (
    condiciones_vigentes,
    regla_calendario_vigente,
)

DEVENGO = "CUENTAS_INTERES_DEVENGO"
UN_DIA = timedelta(days=1)
CERO = Decimal(0)


class PeriodoInteresesCuenta(CamelModel):
    periodo: date
    devengado: Decimal
    pagado: Decimal
    retencion: Decimal


class ResumenInteresesCuenta(CamelModel):
    id_cuenta: int
    estado: Literal["AlDia", "Pendiente", "NoDisponible", "NoAplica"]
    procesado_hasta: date | None = None
    pendiente: Decimal = CERO
    periodos: list[PeriodoInteresesCuenta]


def interes_diario(
    saldo: Decimal, tasa_porcentual: Decimal, base_dias: int = calendario.BASE_360
) -> Decimal:
    return calendario.interes_diario(saldo, tasa_porcentual / 100, base_dias)


def corresponde_pago(fecha: date, periodicidad: str | None) -> bool:
    valor = (periodicidad or "Mensual").strip().upper()
    ultimo = fecha.day == monthrange(fecha.year, fecha.month)[1]
    meses = {
        "MENSUAL": 1,
        "BIMESTRAL": 2,
        "TRIMESTRAL": 3,
        "CUATRIMESTRAL": 4,
        "SEMESTRAL": 6,
        "ANUAL": 12,
    }
    if valor in meses:
        return ultimo and fecha.month % meses[valor] == 0
    if valor in {"DIARIA", "DIARIO"}:
        return True
    if valor == "SEMANAL":
        return fecha.weekday() == 6
    if valor == "QUINCENAL":
        return fecha.day == 15 or ultimo
    raise problema(
        409,
        "INTERES_PERIODICIDAD_INVALIDA",
        "Revise la periodicidad vigente de intereses.",
    )


def _guardar_grupo(
    conn: Connection,
    corte: date,
    dia: cierre_diario.Dia,
    contexto: cierre_diario.ContextoCierre,
    agencia: str,
    subproducto: int,
    filas: list[dict],
) -> None:
    total = sum((fila["contabilizado"] for fila in filas), CERO)
    asiento = None
    if total:
        gasto = cuenta_contable(conn, subproducto, "INTERES_GASTO", corte)
        pasivo = filas[0]["pasivo"]
        if gasto == pasivo:
            raise problema(
                409,
                "INTERES_ASIENTO_INVALIDO",
                "Gasto y pasivo de intereses deben ser distintos.",
            )
        asiento = pago.asiento_verificado(
            conn,
            OperacionContable(
                codigo_plantilla=DEVENGO,
                clave_evento=f"CTA-INTERES:{corte.isoformat()}:{agencia}:{subproducto}",
                id_agencia=agencia,
                id_fecha_contable=dia.id_fecha_contable,
                id_usuario=contexto.actor,
                fecha_hora=ahora_ecuador(),
                importes={"INTERES": total},
                cuentas_por_rol={
                    ("PRODUCTO", "INTERES_GASTO"): gasto,
                    ("PRODUCTO", "INTERES_POR_PAGAR"): pasivo,
                },
            ),
            {("DEBITO", gasto): total, ("CREDITO", pasivo): total},
        )
    for fila in filas:
        fila["asiento"] = asiento
    repo.guardar_devengos(conn, filas)
    encolar_evento(
        conn,
        codigo="CTA_INTERES_DEVENGADO",
        sujeto=contexto.usuario.id_usuario,
        organizacion=contexto.usuario.id_organizacion,
        roles=list(contexto.usuario.roles),
        agencia=agencia,
        sesion=contexto.usuario.id_sesion,
        origen=contexto.ip,
        canal="API",
        tabla="Cuentas.InteresDia",
        id_objetivo=corte.isoformat(),
        descripcion="Se devengaron intereses de ahorro.",
        id_interno=contexto.actor,
        cambios={
            "idUsuarioInterno": contexto.actor,
            "idFechaContable": dia.id_fecha_contable,
            "idSubProducto": subproducto,
            "idAsiento": asiento,
            "cuentas": len(filas),
            "devengado": str(sum((fila["interes"] for fila in filas), CERO)),
            "contabilizado": str(total),
        },
    )


def _procesar_dia(
    conn: Connection,
    corte: date,
    dia: cierre_diario.Dia,
    contexto: cierre_diario.ContextoCierre,
) -> None:
    pendientes: dict[int, dict[int, Decimal]] = defaultdict(dict)
    exactos = {}
    for previo in repo.pendientes(conn, corte):
        exactos[previo.IdCuenta, previo.IdPasivo] = previo.Exacto
        if previo.Contabilizado < 0:
            raise problema(
                409, "INTERES_NO_CONCILIADO", "Hay un saldo de intereses sin conciliar."
            )
        if previo.Contabilizado:
            pendientes[previo.IdCuenta][previo.IdPasivo] = previo.Contabilizado

    grupos: dict[tuple[str, int], list[dict]] = defaultdict(list)
    tasas = {}
    pasivos = {}
    bases: dict[int, int] = {}
    vencidas = []
    repo.guardar_dia(conn, corte, dia.id_fecha_contable)
    for fila in repo.al_corte(conn, corte):
        sub = fila.Subproducto
        if sub is None or fila.Saldo < 0:
            raise problema(
                409,
                "INTERES_BASE_INVALIDA",
                "Revise el saldo y el subproducto históricos de ahorros.",
            )
        if sub not in tasas:
            tasas[sub] = condiciones_vigentes(
                conn, sub, corte, "SIS", incluir_reemplazadas=True
            )
        condicion = tasas[sub]
        if condicion is None:
            if fila.Saldo or pendientes[fila.IdCuenta]:
                raise problema(
                    409,
                    "INTERES_CONDICION_FALTANTE",
                    "Hay ahorros sin condiciones vigentes al corte.",
                )
            continue
        tasa = condicion["tasa_interes_anual"]
        if tasa and fila.Saldo:
            if sub not in pasivos:
                pasivos[sub] = cuenta_contable(conn, sub, "INTERES_POR_PAGAR", corte)
                bases[sub] = regla_calendario_vigente(conn, sub, corte).base_dias
            pasivo = pasivos[sub]
            diario = interes_diario(fila.Saldo, tasa, bases[sub])
            anterior = exactos.get((fila.IdCuenta, pasivo), CERO)
            saldo_contable = pendientes[fila.IdCuenta].get(pasivo, CERO)
            incremento = max(CERO, pago.centavos(anterior + diario)) - saldo_contable
            if incremento < 0:
                raise problema(
                    409,
                    "INTERES_NO_CONCILIADO",
                    "El acumulado no coincide con su auxiliar de intereses.",
                )
            if incremento:
                pendientes[fila.IdCuenta][pasivo] = saldo_contable + incremento
            grupos[fila.Agencia, sub].append(
                {
                    "cuenta": fila.IdCuenta,
                    "fecha": corte,
                    "condicion": condicion["id_condicion"],
                    "subproducto": sub,
                    "pasivo": pasivo,
                    "saldo": fila.Saldo,
                    "tasa": tasa,
                    "interes": diario,
                    "contabilizado": incremento,
                }
            )
        if pendientes[fila.IdCuenta] and corresponde_pago(
            corte, condicion["periodicidad_interes"]
        ):
            vencidas.append(fila)

    for (agencia, sub), filas in sorted(grupos.items()):
        _guardar_grupo(conn, corte, dia, contexto, agencia, sub, filas)
    for fila in vencidas:
        actual = repo.cuenta(conn, fila.IdCuenta, fila.Agencia)
        if actual is None:
            raise problema(
                409,
                "INTERES_CUENTA_NO_OPERABLE",
                "Revise una cuenta con intereses por capitalizar.",
            )
        pago.capitalizar(
            conn,
            actual,
            corte,
            dia.fecha,
            dia.id_fecha_contable,
            contexto.actor,
            contexto.ip,
            pendientes[fila.IdCuenta],
            usuario=contexto.usuario,
        )


def verificar(conn: Connection, dia: cierre_diario.Dia) -> cierre_diario.Resultado:
    inicio = get_settings().e613_inicio_devengo
    if inicio is None or dia.fecha < inicio:
        return cierre_diario.Resultado(
            "NO_DISPONIBLE", None, "Devengo de ahorros fuera de su vigencia."
        )
    if not repo.instalado(conn):
        return cierre_diario.Resultado(
            "FALLIDO", 1, "Falta instalar la migración de intereses de ahorros."
        )
    primero, ultimo = repo.rango_procesado(conn)
    if primero is not None and primero != inicio:
        return cierre_diario.Resultado(
            "FALLIDO", 1, "La fecha inicial difiere de la instalada."
        )
    dias = max(0, (dia.fecha - (ultimo or inicio - UN_DIA)).days)
    return cierre_diario.Resultado(
        "OK", dias, "Días de interés de ahorros listos para procesar."
    )


def aplicar(
    conn: Connection, dia: cierre_diario.Dia, contexto: cierre_diario.ContextoCierre
) -> None:
    inicio = get_settings().e613_inicio_devengo
    if inicio is None or dia.fecha < inicio:
        return
    contabilidad.bloquear_contabilizacion(conn)
    primero, ultimo = repo.rango_procesado(conn)
    if primero is not None and primero != inicio:
        raise problema(
            409, "INTERES_INICIO_INVALIDO", "La fecha inicial difiere de la instalada."
        )
    corte = (ultimo + UN_DIA) if ultimo is not None else inicio
    while corte <= dia.fecha:
        _procesar_dia(conn, corte, dia, contexto)
        corte += UN_DIA


def resumen(
    conn: Connection, id_cuenta: int, agencia: str, *, incluir_periodos: bool = True
) -> ResumenInteresesCuenta:
    cuenta = repo.cuenta(conn, id_cuenta, agencia)
    if cuenta is None:
        raise problema(
            404, "CUENTA_NO_ENCONTRADA", "La cuenta no existe en esta agencia."
        )
    if cuenta.TipoCuenta != "Ahorro" or cuenta.Estado in {
        "PendienteDeposito",
        "Anulada",
    }:
        return ResumenInteresesCuenta(
            id_cuenta=id_cuenta, estado="NoAplica", periodos=[]
        )
    if cuenta.FechaActivacion is None:
        return ResumenInteresesCuenta(
            id_cuenta=id_cuenta, estado="NoDisponible", periodos=[]
        )
    instalado = repo.instalado(conn)
    inicio = get_settings().e613_inicio_devengo
    primero, hasta = repo.rango_procesado(conn) if instalado else (None, None)
    hoy = obtener_fecha_contable_actual(conn)["fecha"] if instalado and inicio else None
    activa_desde = (cuenta.FechaActivacion - timedelta(hours=5)).date()
    anterior = hoy - UN_DIA if hoy else None
    al_dia = (
        inicio is not None
        and anterior is not None
        and (
            anterior < max(inicio, activa_desde)
            or (primero == inicio and hasta is not None and hasta >= anterior)
        )
    )
    pendiente = (
        sum((f.Contabilizado for f in repo.pendientes(conn, hasta, id_cuenta)), CERO)
        if hasta
        else CERO
    )
    periodos = (
        [
            PeriodoInteresesCuenta(
                periodo=f.Periodo,
                devengado=f.Devengado,
                pagado=f.Bruto - f.Retencion,
                retencion=f.Retencion,
            )
            for f in repo.periodos(conn, id_cuenta)
        ]
        if instalado and incluir_periodos
        else []
    )
    estado: Literal["AlDia", "Pendiente", "NoDisponible", "NoAplica"]
    if not instalado or inicio is None:
        estado = "NoDisponible"
    elif al_dia or cuenta.Estado == "Cerrada":
        estado = "AlDia"
    else:
        estado = "Pendiente"
    return ResumenInteresesCuenta(
        id_cuenta=id_cuenta,
        estado=estado,
        procesado_hasta=hasta,
        pendiente=pendiente,
        periodos=periodos,
    )
