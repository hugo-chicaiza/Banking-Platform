"""Impuesto de las comisiones de E7-05 (D-18).

Con `FUNCION_COMISION_IMPUESTO` apagada las comisiones no cambian. Encendida, toda comisión
que se cobre necesita un tratamiento vigente: la falta de configuración es un error, nunca una
exención. La tarifa y la exoneración las resuelve antes E1-12.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.parametros import general
from app.modules.parametros.schemas import CobroComision, ImpuestoComision

FUNCION = "FUNCION_COMISION_IMPUESTO"
PORCENTAJE = "TRX_IMPUESTO_COMISION_PORCENTAJE"
COMPONENTE = "IMPUESTO"
_CENTAVO = Decimal("0.01")
_CIEN = Decimal(100)


@dataclass(frozen=True)
class Regla:
    id_tratamiento: int
    tratamiento: Literal["GRAVADA", "EXENTA", "NO_SUJETA"]
    tarifa_incluye: bool = False
    porcentaje: Decimal | None = None
    id_porcentaje: int | None = None

    def efecto(self) -> tuple[str, bool, Decimal | None]:
        return self.tratamiento, self.tarifa_incluye, self.porcentaje


def no_configurado(detalle: str) -> Exception:
    return problema(503, "IMPUESTO_COMISION_NO_CONFIGURADO", detalle)


def calcular(cobro: CobroComision, regla: Regla) -> CobroComision:
    """El cobro con su impuesto. `monto_cobrar` pasa a ser el total que se debita."""
    base, impuesto = cobro.monto_cobrar, Decimal("0.00")
    if regla.porcentaje is not None:
        if regla.tarifa_incluye:
            total = base
            base = (total * _CIEN / (_CIEN + regla.porcentaje)).quantize(
                _CENTAVO, ROUND_HALF_UP
            )
            impuesto = total - base
        else:
            impuesto = (base * regla.porcentaje / _CIEN).quantize(
                _CENTAVO, ROUND_HALF_UP
            )
    return cobro.model_copy(
        update={
            "monto_cobrar": base + impuesto,
            "impuesto": ImpuestoComision(
                id_comision_impuesto=regla.id_tratamiento,
                tratamiento=regla.tratamiento,
                base=base,
                porcentaje=regla.porcentaje,
                id_parametro_valor=regla.id_porcentaje,
                monto=impuesto,
            ),
        }
    )


def _activa(conn: Connection, fecha: date) -> bool:
    try:
        general.verificar_funcion(conn, FUNCION, fecha)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return False
    return True


def _regla(conn: Connection, id_comision: int, fecha: date) -> Regla | None:
    """None si la función está apagada en esa fecha."""
    if not _activa(conn, fecha):
        return None
    fila = (
        conn.execute(
            text("""
            SELECT IdComisionImpuesto, Tratamiento, TarifaIncluyeImpuesto
            FROM Transacciones.ComisionImpuesto
            WHERE IdComision=:comision AND VigenciaDesde<=:fecha
              AND (VigenciaHasta IS NULL OR VigenciaHasta>:fecha)
            """),
            {"comision": id_comision, "fecha": fecha},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise no_configurado("Falta el tratamiento tributario de la comisión.")
    if fila["Tratamiento"] != "GRAVADA":
        return Regla(fila["IdComisionImpuesto"], fila["Tratamiento"])
    try:
        id_valor, porcentaje = general.valor_vigente(conn, PORCENTAJE, fecha)
    except HTTPException as error:
        if error.status_code not in (404, 422):
            raise
        raise no_configurado(
            "Falta el porcentaje del impuesto de la comisión."
        ) from None
    if not isinstance(porcentaje, Decimal):
        raise no_configurado("El porcentaje del impuesto no es válido.")
    return Regla(
        fila["IdComisionImpuesto"],
        "GRAVADA",
        bool(fila["TarifaIncluyeImpuesto"]),
        porcentaje,
        id_valor,
    )


def aplicar(
    conn: Connection,
    cobros: list[CobroComision],
    fecha_contable: date,
    fecha_real: date,
) -> list[CobroComision]:
    """Agrega el impuesto vigente en la fecha contable a cada comisión que se cobra.

    Si la regla cambió entre la fecha real y la contable (por ejemplo, después del corte del
    último día), no se elige una: se rechaza.
    """
    resultado = []
    for cobro in cobros:
        if cobro.monto_cobrar <= 0:
            resultado.append(cobro)
            continue
        regla = _regla(conn, cobro.id_comision, fecha_contable)
        if fecha_real != fecha_contable:
            real = _regla(conn, cobro.id_comision, fecha_real)
            if (real and real.efecto()) != (regla and regla.efecto()):
                raise problema(
                    409,
                    "IMPUESTO_VIGENCIA_INCOMPATIBLE",
                    "El impuesto cambia entre la fecha de la operación y la contable.",
                )
        resultado.append(calcular(cobro, regla) if regla else cobro)
    return resultado


def persistir(conn: Connection, id_principal: int, cobro: CobroComision) -> None:
    if cobro.impuesto is None:
        return
    conn.execute(
        text("""
            UPDATE Transacciones.TransaccionComision
            SET IdComisionImpuesto=:tratamiento, BaseImponible=:base,
                PorcentajeImpuesto=:porcentaje, IdParametroImpuesto=:valor,
                MontoImpuesto=:impuesto
            WHERE IdTransaccion=:principal AND IdComision=:comision
            """),
        {
            "tratamiento": cobro.impuesto.id_comision_impuesto,
            "base": cobro.impuesto.base,
            "porcentaje": cobro.impuesto.porcentaje,
            "valor": cobro.impuesto.id_parametro_valor,
            "impuesto": cobro.impuesto.monto,
            "principal": id_principal,
            "comision": cobro.id_comision,
        },
    )
