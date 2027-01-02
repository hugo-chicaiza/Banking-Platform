"""DTO de Transacciones (OpenAPI `TRX01`..`TRX03`)."""

from datetime import date

from pydantic import Field

from app.core.api.schemas import CamelModel, Money
from app.modules.caja.schemas import FechaHoraEc


class Transaccion(CamelModel):
    """`idTerminal` sale de Transaccion.IdATM (la tabla no tiene IdTerminal)."""

    id_transaccion: int
    numero_comprobante: str | None = None
    registro_unico: str | None = None
    mti: str | None = None
    stan: str | None = None
    rrn: str | None = None
    tipo_operacion: str | None = None
    tipo_transaccion: str | None = None
    nombre_tipo_propio: str | None = Field(
        default=None,
        description="Tipo propio de la cooperativa con el que se registró (PAR-I04).",
    )
    id_cuenta: int | None = None
    id_cuenta_destino: int | None = None
    id_tarjeta: int | None = None
    id_canal: int | None = None
    id_terminal: int | None = None
    id_agencia: str | None = None
    id_jornada_caja: int | None = None
    id_transaccion_relacionada: int | None = None
    monto: Money | None = None
    codigo_respuesta: str | None = None
    estado: str | None = None
    id_fecha_contable: int | None = None
    fecha_hora_sistema: FechaHoraEc | None = None
    creado_por: int | None = None


class MovimientoCuentaTransaccion(CamelModel):
    id_movimiento: int
    id_cuenta: int
    tipo_movimiento: str
    rol_cuenta: str | None = None
    monto: Money


class MovimientoCajaTransaccion(CamelModel):
    id_movimiento_caja: int
    id_jornada_caja: int
    codigo_tipo_movimiento: str
    naturaleza: str
    monto: Money


class ImpuestoTransaccion(CamelModel):
    tratamiento: str
    base_imponible: Money
    porcentaje: float | None = None
    monto: Money


class ComisionTransaccion(CamelModel):
    """`monto_aplicado` es el total cobrado, con el impuesto si se aplicó."""

    id_comision: int
    monto_aplicado: Money
    impuesto: ImpuestoTransaccion | None = None
    exonerada: bool
    motivo_exoneracion: str | None = None
    id_transaccion_cobro: int | None = None


class AsientoTransaccion(CamelModel):
    id_asiento_contable: int
    numero_asiento: str
    fecha_asiento: date
    estado: str
    total: Money


class PersonaTransaccion(CamelModel):
    rol: str
    nombre: str | None = None
    tipo_documento: str | None = None
    documento_enmascarado: str | None = None
    documento_verificado: bool
    declara_origen_fondos: bool


class AprobacionTransaccion(CamelModel):
    id_solicitud: int
    estado: str | None = None
    solicitante: str | None = None
    aprobador: str | None = None


class ReversoTransaccion(CamelModel):
    id_transaccion: int
    numero_comprobante: str | None = None
    estado: str
    fecha_hora_sistema: FechaHoraEc
    motivo: str | None = None
    fecha_valor: date | None = None


class ImpresionesTransaccion(CamelModel):
    total: int
    reimpresiones: int


class TransaccionDetalle(Transaccion):
    """TRX-02 (E7-12). `reverso` es la transacción que reversó a esta; `motivoReverso`
    y `fechaValor` solo tienen valor si esta transacción es un reverso."""

    motivo_reverso: str | None = None
    fecha_valor: date | None = None
    movimientos_cuenta: list[MovimientoCuentaTransaccion]
    movimientos_caja: list[MovimientoCajaTransaccion]
    comisiones: list[ComisionTransaccion]
    asientos: list[AsientoTransaccion]
    persona: PersonaTransaccion | None = None
    aprobacion: AprobacionTransaccion | None = None
    reverso: ReversoTransaccion | None = None
    impresiones: ImpresionesTransaccion | None = None


class RechazoSinCuenta(CamelModel):
    id_rechazo_sin_cuenta: int
    cuenta_solicitada: int
    tipo_transaccion: str
    id_canal: int | None = None
    id_agencia: str
    id_jornada_caja: int
    monto: Money
    codigo_respuesta: str
    estado: str
    fecha_hora_sistema: FechaHoraEc
    creado_por: int


class PageTransaccion(CamelModel):
    items: list[Transaccion | RechazoSinCuenta]
    page: int
    page_size: int
    total: int
