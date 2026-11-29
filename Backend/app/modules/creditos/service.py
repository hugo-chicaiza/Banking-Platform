import logging
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.creditos import amortizacion, repository
from app.modules.creditos.schemas import (
    CondicionesCredito,
    RubroCredito,
    Simulacion,
    SimulacionRequest,
)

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
    plazos = [t["plazo_maximo_meses"] for t in candidatas]
    objetivo = min(plazos) if plazo_meses is not None else max(plazos)
    return [t for t in candidatas if t["plazo_maximo_meses"] == objetivo]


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
    hoy = hoy or _hoy()
    tasas = repository.tasas_vigentes(
        conn, id_tipo_credito, hoy, id_producto, id_sub_producto
    )
    candidatas = [
        t
        for t in tasas
        if (monto is None or _monto_en_rango(t, monto))
        and (plazo_meses is None or plazo_meses <= t["plazo_maximo_meses"])
    ]
    if not candidatas:
        raise _sin_tasa_vigente()
    tasa = _tasa_unica(_del_tramo(candidatas, plazo_meses))
    return CondicionesCredito(
        **tasa,
        seguros=[
            RubroCredito(**r)
            for r in repository.seguros_activos(conn, id_tipo_credito, hoy)
        ],
        impuestos=[
            RubroCredito(**r)
            for r in repository.impuestos_activos(conn, id_tipo_credito, hoy)
        ],
    )


def simular(
    conn: Connection, datos: SimulacionRequest, hoy: date | None = None
) -> Simulacion:
    """CRE-02: tabla de amortización con seguros e impuestos. No guarda nada.

    Raises:
        HTTPException 404 TASA_NO_VIGENTE (no hay tasa vinculada vigente)
        HTTPException 422 PRODUCTO_REQUERIDO
        HTTPException 422 MONTO_FUERA_DE_RANGO
        HTTPException 422 PLAZO_SUPERA_MAXIMO
        HTTPException 500 TASA_VIGENTE_DUPLICADA
    """
    _exigir_producto(datos.id_producto, datos.id_sub_producto)
    hoy = hoy or _hoy()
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
    por_plazo = [t for t in por_monto if datos.plazo_meses <= t["plazo_maximo_meses"]]
    if not por_plazo:
        raise problema(
            422,
            "PLAZO_SUPERA_MAXIMO",
            "El plazo supera el máximo de la tasa vigente.",
        )
    tasa = _tasa_unica(_del_tramo(por_plazo, datos.plazo_meses))

    plan = amortizacion.calcular_plan(
        monto=datos.monto,
        plazo_meses=datos.plazo_meses,
        tasa_nominal_anual=tasa["tasa_nominal_anual"],
        sistema=datos.sistema_amortizacion,
        primer_vencimiento=datos.fecha_primer_vencimiento
        or amortizacion.sumar_meses(hoy, 1),
        seguros=repository.seguros_activos(conn, datos.id_tipo_credito, hoy),
        impuestos=repository.impuestos_activos(conn, datos.id_tipo_credito, hoy),
    )
    return Simulacion(
        tasa_nominal_anual=tasa["tasa_nominal_anual"],
        cuota_referencial=plan[0].valor,
        total_intereses=sum((c.interes for c in plan), Decimal(0)),
        total_seguros=sum((c.total_seguros for c in plan), Decimal(0)),
        total_impuestos=sum((c.total_impuestos for c in plan), Decimal(0)),
        costo_total=sum((c.valor for c in plan), Decimal(0)),
        plan=plan,
    )
