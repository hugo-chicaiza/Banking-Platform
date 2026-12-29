import hashlib
import json
import logging
from datetime import date
from decimal import Decimal
from operator import itemgetter
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.creditos import (
    amortizacion,
    calendario_plan,
    configuracion,
    repository,
)
from app.modules.creditos.configuracion_schemas import Condiciones
from app.modules.creditos.schemas import (
    CondicionesCredito,
    CondicionesSeguro,
    RubroCredito,
    Simulacion,
    SimulacionRequest,
)
from app.modules.parametros.calendario import REGLA_BASE
from app.modules.productos.repository import regla_calendario_vigente

log = logging.getLogger(__name__)


def _hoy() -> date:
    """Fecha de hoy en Ecuador (UTC-5); sirve para decidir qué tasas están vigentes."""
    return ahora_ecuador().date()


def _monto_en_rango(tasa: dict[str, Any], monto: Decimal) -> bool:
    minimo, maximo = tasa["monto_minimo"], tasa["monto_maximo"]
    return (minimo is None or monto >= minimo) and (maximo is None or monto <= maximo)


def _del_tramo(
    candidatas: list[dict[str, Any]], plazo_meses: int | None
) -> list[dict[str, Any]]:
    """Tramos por plazo: cada tasa rige hasta su plazo máximo y gana el tramo más corto que
    cubre el plazo pedido (a 12 meses, el de 24 antes que el de 60). Sin plazo, el tramo
    más largo: es el que dice hasta dónde se puede financiar."""
    if not candidatas:
        return candidatas
    plazo = itemgetter("plazo_maximo_meses") if plazo_meses is None else _tramo_original
    plazos = [plazo(t) for t in candidatas]
    objetivo = min(plazos) if plazo_meses is not None else max(plazos)
    return [t for t in candidatas if plazo(t) == objetivo]


def _tramo_original(tasa: dict[str, Any]) -> int:
    return tasa.get("plazo_tramo", tasa["plazo_maximo_meses"])


def _tasa_unica(candidatas: list[dict[str, Any]]) -> dict[str, Any]:
    """Dos tasas vigentes para la misma consulta es un error de datos, no del cliente."""
    if len(candidatas) > 1:
        # Alerta operativa: hay que corregir las vigencias en Credito.TasaInteres
        log.error(
            "ALERTA más de una tasa vigente para el mismo tipo y monto (DB 55103)"
        )
        raise problema(
            500,
            "TASA_VIGENTE_DUPLICADA",
            "Hay más de una tasa vigente para esta consulta.",
        )
    return candidatas[0]


def _sin_tasa_vigente():
    return problema(
        404,
        "TASA_NO_VIGENTE",
        "No hay una tasa vigente vinculada a este producto para el monto y plazo"
        " indicados. Vincula una tasa al producto o subproducto.",
    )


def _exigir_producto(id_producto: int | None, id_sub_producto: int | None) -> None:
    """Solo rigen las tasas vinculadas: sin producto no hay de dónde tomarlas."""
    if id_producto is None and id_sub_producto is None:
        raise problema(
            422,
            "PRODUCTO_REQUERIDO",
            "Indica el producto o subproducto: la tasa es la vinculada a él.",
        )


def _reglas(conn: Connection, id_sub: int | None, fecha: date) -> Condiciones | None:
    if id_sub is None:
        return None
    filas = configuracion.vigente(conn, "condiciones", id_sub, fecha)
    return Condiciones.model_validate(filas[0]) if filas else None


def _rubros(
    conn: Connection,
    id_tipo: int,
    fecha: date,
    id_sub: int | None,
    *,
    monto: Decimal | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seguros = impuestos = None
    if id_sub is not None:
        seguros = repository.rubros_configurados(conn, "seguros", id_sub, fecha)
        impuestos = repository.rubros_configurados(conn, "impuestos", id_sub, fecha)
    if monto is not None and seguros is not None:
        aplicables = [
            seguro
            for seguro in seguros
            if (seguro.get("monto_desde") or Decimal(0)) <= monto
            and (seguro.get("monto_hasta") is None or monto <= seguro["monto_hasta"])
        ]
        codigos = {seguro["codigo"] for seguro in aplicables}
        obligatorios = {seguro["codigo"] for seguro in seguros if seguro["obligatorio"]}
        if len(codigos) != len(aplicables) or not obligatorios <= codigos:
            raise problema(
                409,
                "SEGURO_RANGO_NO_CONFIGURADO",
                "Revise la configuración de seguros para el monto.",
            )
        seguros = aplicables
    return (
        repository.seguros_activos(conn, id_tipo, fecha)
        if seguros is None
        else seguros,
        repository.impuestos_activos(conn, id_tipo, fecha)
        if impuestos is None
        else impuestos,
    )


def _cubre_plazo(tasa: dict[str, Any], meses: int) -> bool:
    return tasa.get("plazo_minimo_meses", 1) <= meses <= tasa["plazo_maximo_meses"]


def _aplicar_plazos(
    tasas: list[dict[str, Any]], reglas: Condiciones | None
) -> list[dict[str, Any]]:
    if reglas is None:
        return tasas
    vigentes = []
    for tasa in tasas:
        minimo = max(reglas.plazo_minimo_meses, tasa.get("plazo_minimo_meses", 1))
        maximo = min(reglas.plazo_maximo_meses, tasa["plazo_maximo_meses"])
        if minimo <= maximo:
            vigentes.append(
                {
                    **tasa,
                    "plazo_minimo_meses": minimo,
                    "plazo_maximo_meses": maximo,
                    "plazo_tramo": tasa["plazo_maximo_meses"],
                }
            )
    return vigentes


def obtener_condiciones(
    conn: Connection,
    id_tipo_credito: int,
    monto: Decimal | None = None,
    plazo_meses: int | None = None,
    hoy: date | None = None,
    id_producto: int | None = None,
    id_sub_producto: int | None = None,
) -> CondicionesCredito:
    """CRE-01: tasa, plazo máximo, seguros e impuestos vigentes de un tipo de crédito.

    Raises:
        HTTPException 404 TASA_NO_VIGENTE
        HTTPException 422 PRODUCTO_REQUERIDO
        HTTPException 500 TASA_VIGENTE_DUPLICADA
    """
    _exigir_producto(id_producto, id_sub_producto)
    hoy = hoy or (configuracion.fecha_contable(conn) if id_sub_producto else _hoy())
    tasas = repository.tasas_vigentes(
        conn, id_tipo_credito, hoy, id_producto, id_sub_producto
    )
    reglas = _reglas(conn, id_sub_producto, hoy)
    candidatas = [
        t
        for t in _aplicar_plazos(tasas, reglas)
        if (monto is None or _monto_en_rango(t, monto))
        and (plazo_meses is None or _cubre_plazo(t, plazo_meses))
    ]
    if not candidatas:
        raise _sin_tasa_vigente()
    tasa = _tasa_unica(_del_tramo(candidatas, plazo_meses))
    configuracion.validar_tasa_vigente(conn, id_sub_producto, tasa, hoy)
    seguros, impuestos = _rubros(
        conn, id_tipo_credito, hoy, id_sub_producto, monto=monto
    )
    return CondicionesCredito(
        **tasa,
        seguros=[RubroCredito(**r) for r in seguros],
        impuestos=[RubroCredito(**r) for r in impuestos],
    )


def _condiciones_seguro(
    datos: SimulacionRequest,
    seguros: list[dict[str, Any]],
    fecha: date,
) -> CondicionesSeguro | None:
    if not seguros:
        return None
    rubros = [
        RubroCredito.model_validate(r) for r in sorted(seguros, key=lambda r: r["id"])
    ]
    enviado = {
        "tipo": datos.id_tipo_credito,
        "producto": datos.id_producto,
        "subproducto": datos.id_sub_producto,
        "monto": str(datos.monto.normalize()),
        "plazo": datos.plazo_meses,
        "sistema": datos.sistema_amortizacion.value,
        "fecha": fecha.isoformat(),
        "rubros": [r.model_dump(mode="json") for r in rubros],
    }
    huella = hashlib.sha256(json.dumps(enviado, sort_keys=True).encode()).hexdigest()
    return CondicionesSeguro(huella=huella, rubros=rubros)


def _primer_vencimiento_invalido() -> HTTPException:
    return problema(
        422,
        "PRIMER_VENCIMIENTO_INVALIDO",
        "El primer vencimiento debe ser posterior a la fecha del crédito.",
    )


def simular(
    conn: Connection,
    datos: SimulacionRequest,
    hoy: date | None = None,
    *,
    agencia: str | None = None,
) -> Simulacion:
    """CRE-02: tabla de amortización con seguros e impuestos. No guarda nada.

    Los vencimientos siguen la regla vigente del subproducto; los feriados locales son los
    de la ciudad de `agencia` y, sin ella, solo cuentan los nacionales.

    Raises:
        HTTPException 404 TASA_NO_VIGENTE (no hay tasa vinculada vigente)
        HTTPException 422 PRODUCTO_REQUERIDO
        HTTPException 422 MONTO_FUERA_DE_RANGO
        HTTPException 422 PLAZO_SUPERA_MAXIMO
        HTTPException 422 PRIMER_VENCIMIENTO_INVALIDO
        HTTPException 422 PLAN_NO_AMORTIZA
        HTTPException 500 TASA_VIGENTE_DUPLICADA
    """
    _exigir_producto(datos.id_producto, datos.id_sub_producto)
    hoy = hoy or (
        configuracion.fecha_contable(conn) if datos.id_sub_producto else _hoy()
    )
    tasas = repository.tasas_vigentes(
        conn, datos.id_tipo_credito, hoy, datos.id_producto, datos.id_sub_producto
    )
    if not tasas:
        raise _sin_tasa_vigente()
    por_monto = [t for t in tasas if _monto_en_rango(t, datos.monto)]
    if not por_monto:
        raise problema(
            422,
            "MONTO_FUERA_DE_RANGO",
            "El monto está fuera del rango de la tasa vigente.",
        )
    reglas = _reglas(conn, datos.id_sub_producto, hoy)
    if (
        reglas is not None
        and datos.sistema_amortizacion not in reglas.sistemas_amortizacion
    ):
        raise problema(
            422,
            "AMORTIZACION_NO_PERMITIDA",
            "El sistema no aplica al modelo comercial.",
        )
    por_plazo = [
        t
        for t in _aplicar_plazos(por_monto, reglas)
        if _cubre_plazo(t, datos.plazo_meses)
    ]
    if not por_plazo:
        raise problema(
            422,
            "PLAZO_SUPERA_MAXIMO",
            "El plazo no está en el rango de la tasa vigente.",
        )
    tasa = _tasa_unica(_del_tramo(por_plazo, datos.plazo_meses))
    configuracion.validar_tasa_vigente(conn, datos.id_sub_producto, tasa, hoy)
    seguros, impuestos = _rubros(
        conn, datos.id_tipo_credito, hoy, datos.id_sub_producto, monto=datos.monto
    )

    regla = (
        regla_calendario_vigente(conn, datos.id_sub_producto, hoy)
        if datos.id_sub_producto
        else REGLA_BASE
    )
    primero = datos.fecha_primer_vencimiento or amortizacion.sumar_meses(hoy, 1)
    if primero <= hoy:
        raise _primer_vencimiento_invalido()
    fechas = calendario_plan.fechas(
        conn,
        regla,
        inicio=hoy,
        primer_vencimiento=primero,
        plazo_meses=datos.plazo_meses,
        agencia=agencia,
    )
    # Al mover al día hábil anterior también puede quedar en el pasado
    if fechas[0].vencimiento <= hoy:
        raise _primer_vencimiento_invalido()
    plan = amortizacion.calcular_plan(
        monto=datos.monto,
        plazo_meses=datos.plazo_meses,
        tasa_nominal_anual=tasa["tasa_nominal_anual"],
        sistema=datos.sistema_amortizacion,
        primer_vencimiento=primero,
        seguros=seguros,
        impuestos=impuestos,
        fechas=fechas,
        base_dias=regla.base_dias,
    )
    if any(cuota.capital < 0 for cuota in plan):
        raise problema(
            422,
            "PLAN_NO_AMORTIZA",
            "La primera cuota queda muy lejos: el interés supera el valor de la cuota.",
        )
    return Simulacion(
        tasa_nominal_anual=tasa["tasa_nominal_anual"],
        cuota_referencial=plan[0].valor,
        total_intereses=sum((c.interes for c in plan), Decimal(0)),
        total_seguros=sum((c.total_seguros for c in plan), Decimal(0)),
        total_impuestos=sum((c.total_impuestos for c in plan), Decimal(0)),
        costo_total=sum((c.valor for c in plan), Decimal(0)),
        plan=plan,
        condiciones_seguro=_condiciones_seguro(datos, seguros, hoy),
        regla_calendario=calendario_plan.documentar(regla, hoy),
    )
