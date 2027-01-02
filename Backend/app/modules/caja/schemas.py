"""DTO de Caja (OpenAPI `CAJ01`..`CAJ18`). camelCase en el JSON, Decimal en Python."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import SkipJsonSchema

from app.core.api.schemas import CamelModel, Money, ValidarDecimal

# Tipos compartidos (CAJ-05 y siguientes)

ZONA_ECUADOR = ZoneInfo("America/Guayaquil")
INT32_MAX = 2_147_483_647


def a_ecuador(valor: datetime) -> datetime:
    """Interpreta las fechas de la BD como hora local de Ecuador."""
    if valor.tzinfo is None:
        return valor.replace(tzinfo=ZONA_ECUADOR)
    return valor.astimezone(ZONA_ECUADOR)


FechaHoraEc = Annotated[datetime, AfterValidator(a_ecuador)]


# E7-12: fin de día de la agencia
class PendienteFinDeDia(CamelModel):
    tipo: str
    id: int
    enlace: str


class PuntoFinDeDia(CamelModel):
    """`pendientes` lista hasta 50 elementos; `cantidad` es el total."""

    codigo: str
    nombre: str
    estado: Literal["OK", "FALLIDO", "NO_DISPONIBLE"]
    cantidad: int | None
    detalle: str
    pendientes: list[PendienteFinDeDia]


class FinDeDia(CamelModel):
    id_agencia: str
    fecha: date
    id_fecha_contable: int
    dia_cerrado: bool
    listo: bool
    puntos: list[PuntoFinDeDia]


# CAJ-01
class CajaFisica(CamelModel):
    id_caja_fisica: int
    id_agencia: str | None = None
    codigo_caja: str | None = None
    estado: bool | None = None
    descripcion_estado: str | None = None
    limite_efectivo_caja: Money | None = None
    monto_minimo_apertura: Money | None = Field(
        default=None,
        description="Mínimo vigente hoy para la dotación INICIAL en la agencia; null si no se exige.",
    )


class CajaFisicaCrear(CamelModel):
    """Alta administrativa. El máximo de efectivo se configura por aprobación."""

    model_config = ConfigDict(extra="forbid")
    id_agencia: Annotated[str, StringConstraints(pattern=r"^[0-9]{3}$")]
    codigo_caja: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=30,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
        ),
    ]
    estado: StrictBool = Field(default=True, description="True activa; false inactiva.")
    descripcion_estado: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=150,
                pattern=r"^[^\x00-\x1f\x7f]+$",
            ),
        ]
        | None
    ) = Field(default=None, description="Obligatoria si el alta es inactiva.")


# --- CAJ-02: Consulta de jornadas ------------------------------------


class Jornada(CamelModel):
    id_jornada_caja: int
    id_usuario: int
    id_caja_fisica: int
    id_agencia: str
    # Igual que el resto de Caja: hora de Ecuador con su desfase (-05:00)
    fecha_hora_apertura: FechaHoraEc
    fecha_hora_cierre: FechaHoraEc | None = None
    dinero_inicial: Money
    estado: Literal["ABIERTA", "CERRADA", "CANCELADA"]
    observacion: str | None = None


class JornadaActual(Jornada):
    monto_minimo_apertura: Money | None = Field(
        default=None,
        description="Mínimo vigente hoy para la dotación INICIAL en la agencia; null si no se exige.",
    )


class PageJornada(CamelModel):
    items: list[Jornada]
    page: int
    page_size: int
    total: int


# --- CAJ-05: tipos y validaciones compartidas ---

MontoPositivo = Annotated[
    Decimal,
    Field(gt=0, max_digits=18, decimal_places=2),
    ValidarDecimal,
]

MontoNoNegativo = Annotated[
    Decimal,
    Field(ge=0, max_digits=18, decimal_places=2),
    ValidarDecimal,
]

IdInt = Annotated[int, Field(gt=0, le=INT32_MAX)]

Texto500 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
]


class Entrada(CamelModel):
    """Modelo base para validar cuerpos de petición."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        extra="forbid",
    )


# --- CAJ-08: dotaciones de la jornada ----------


class Dotacion(CamelModel):
    id_dotacion_caja: int
    id_jornada_caja: int | None = None
    id_boveda: int | None = None
    tipo_dotacion: str | None = None
    monto: Money | None = None
    id_movimiento_boveda: int | None = None
    id_asiento_contable: int | None = None
    boveda_bajo_minimo: bool | None = None
    estado: str | None = None


# --- CAJ-12: movimientos de caja ----------


class MovimientoCaja(CamelModel):
    id_movimiento_caja: int
    id_transaccion: int | None = None
    id_jornada_caja: int | None = None
    id_tipo_movimiento: int | None = None
    codigo_tipo_movimiento: str | None = None
    tipo_transaccion: str | None = Field(
        default=None, description="Tipo de negocio, por ejemplo Aporte_Certificado."
    )
    tipo_operacion: str | None = Field(
        default=None, description="Distingue una operación normal de su reverso."
    )
    estado_transaccion: str | None = None
    id_transaccion_relacionada: int | None = None
    naturaleza: str | None = None
    monto: Money | None = None
    fecha_hora: FechaHoraEc | None = None
    observacion: str | None = None
    id_asiento_contable: int | None = None


class PageMovimientoCaja(CamelModel):
    items: list[MovimientoCaja]
    page: int
    page_size: int
    total: int


# --- CAJ-14: consultar cuadre ----------


class CuadreCaja(CamelModel):
    id_cuadre_caja: int
    id_jornada_caja: int | None = None
    id_usuario: int | None = None
    fecha_hora_cuadre: FechaHoraEc | None = None
    saldo_inicial: Money | None = None
    total_dotaciones: Money | None = None
    total_depositos: Money | None = None
    total_retiros: Money | None = None
    total_pagos: Money | None = None
    total_devoluciones_boveda: Money | None = None
    saldo_esperado: Money | None = None
    saldo_final_fisico: Money | None = None
    diferencia_dinero: Money | None = None
    estado_cuadre: str
    id_autorizado_por: int | None = None
    id_fecha_contable: int | None = None
    observaciones: str | None = None


# --- CAJ-06: cancelación de jornada ----------


class ReversoRequest(Entrada):
    """Motivo de cancelación de jornada o reverso."""

    motivo: Texto500


# --- CAJ-03: apertura de jornada ----------


class JornadaOpen(Entrada):
    id_caja_fisica: IdInt
    dinero_inicial: MontoNoNegativo
    observacion: Texto500 | None = None


# --- CAJ-07: dotación ----------


class Desglose(Entrada):
    """Entrada como el cuerpo que la contiene: campos desconocidos son 400."""

    id_denominacion: IdInt
    cantidad: Annotated[int, Field(strict=True, gt=0, le=100_000)]


DesgloseLista = Annotated[
    list[Desglose],
    Field(min_length=1, max_length=30),
]


def sin_denominaciones_repetidas(
    desglose: list[Desglose] | None,
) -> None:
    if desglose is None:
        return

    ids = [d.id_denominacion for d in desglose]

    if len(ids) != len(set(ids)):
        raise ValueError("El desglose repite una denominación")


class AutorizadorDotacion(CamelModel):
    id_usuario: int
    nombre_completo: str
    # Distingue homónimos en la lista: el rol más alto (ADMIN o SUPERVISOR).
    rol: str | None = None


class SolicitarDotacion(Entrada):
    id_boveda: IdInt
    autorizado_por: IdInt
    tipo_dotacion: Literal["INICIAL", "ADICIONAL"]
    desglose: DesgloseLista
    observacion: Texto500 | None = None

    @model_validator(mode="after")
    def _desglose_unico(self) -> "SolicitarDotacion":
        sin_denominaciones_repetidas(self.desglose)
        return self


class RechazarDotacion(Entrada):
    motivo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class SolicitudDotacion(CamelModel):
    id_solicitud: int
    id_jornada: int
    id_boveda: int
    id_agencia: str
    id_fecha_contable: int
    solicitado_por: int
    autorizado_por: int
    fecha_solicitud: datetime
    tipo_dotacion: Literal["INICIAL", "ADICIONAL"]
    desglose: list[Desglose]
    monto: Money
    observacion: str | None
    estado: Literal["PENDIENTE", "CADUCADA", "CONFIRMADA", "RECHAZADA"]
    resuelto_por: int | None
    fecha_resolucion: datetime | None
    motivo: str | None
    id_dotacion_caja: int | None
    asignada_a_mi: bool = Field(
        default=False,
        description=(
            "true solo si la solicitud está PENDIENTE (vigente) y la sesión es el "
            "supervisor asignado en autorizadoPor, distinto de quien la pidió. Lo "
            "calcula el backend con la identidad autenticada. Orienta la bandeja: "
            "confirmar y rechazar vuelven a validar rol, agencia, asignación y "
            "habilitación, y pueden responder 403 aunque sea true."
        ),
    )


# --- CAJ-13: generar cuadre ----------


class CuadreCajaCreate(Entrada):
    observaciones: Texto500 | None = None


# --- CAJ-16: conteo físico ----------


class ConteoFisico(Entrada):
    saldo_final_fisico: MontoNoNegativo
    observaciones: Texto500 | None = None


# --- CAJ-15: devolución a bóveda ----------


class DevolucionRequest(Entrada):
    id_cuadre_caja: IdInt | None = Field(
        default=None, description="Omitir para una devolución parcial antes del cuadre."
    )
    id_boveda_destino: IdInt
    autorizado_por: IdInt | None = Field(
        default=None,
        description="El cajero lo asigna al solicitar. En la confirmación se usa la sesión.",
    )
    desglose: DesgloseLista
    observacion: Texto500 | None = None

    @model_validator(mode="after")
    def _desglose_unico(self) -> "DevolucionRequest":
        sin_denominaciones_repetidas(self.desglose)
        return self


class Devolucion(CamelModel):
    id_devolucion_caja: int
    id_jornada_caja: int | None = None
    id_cuadre_caja: int | None = None
    id_boveda_destino: int | None = None
    monto: Money | None = None
    id_movimiento_boveda: int | None = None
    supera_limite_maximo: bool | None = None
    id_asiento_contable: int | None = None


class SolicitudDevolucion(CamelModel):
    clave: str
    solicitado_por: int
    autorizado_por: int
    datos: DevolucionRequest
    resultado: Devolucion | None = None
    monto: Money
    cancelada: bool = False


class BorradorConteo(Entrada):
    desglose: DesgloseLista

    @model_validator(mode="after")
    def _desglose_unico(self) -> "BorradorConteo":
        sin_denominaciones_repetidas(self.desglose)
        return self


# --- CAJ-17: autorización del cuadre ----------


class AutorizacionCuadre(Entrada):
    autorizado_por: IdInt | None = Field(
        default=None, description="ID interno del supervisor de la sesión, si se envía."
    )
    observaciones: Texto500 | None = None


# --- CAJ-09: depósito en ventanilla ----------


RegistroUnico = Annotated[
    str,
    StringConstraints(
        min_length=12,
        max_length=12,
        pattern=r"^[A-Za-z0-9]{12}$",
    ),
]


class OperacionVentanilla(Entrada):
    """Depósito CAJ-09 y retiro CAJ-11."""

    id_cuenta: IdInt
    monto: MontoPositivo
    registro_unico: RegistroUnico
    desglose: DesgloseLista | None = None
    observacion: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=300,
            ),
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _desglose_unico(self) -> "OperacionVentanilla":
        sin_denominaciones_repetidas(self.desglose)
        return self


CodigoTipoDocumento = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=10, pattern=r"^[A-Za-z0-9]+$"
    ),
]


class DepositanteVentanilla(Entrada):
    """Quién trae el efectivo (E7-03).

    El titular y el autorizado se identifican por su cliente. El documento revisado es
    opcional para el titular; sin él, el comprobante no muestra el saldo (E7-07).
    """

    rol: Literal["Titular", "Autorizado", "Tercero"]
    id_cliente: IdInt | None = None
    tipo_documento: CodigoTipoDocumento | None = None
    numero_documento: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=3,
                max_length=20,
                pattern=r"^[A-Za-z0-9]+$",
            ),
        ]
        | None
    ) = None
    nombre: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=3, max_length=150),
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _segun_rol(self) -> "DepositanteVentanilla":
        documento = (self.tipo_documento, self.numero_documento)
        if self.rol != "Tercero":
            if self.id_cliente is None or self.nombre is not None:
                raise ValueError("El titular y el autorizado se indican por idCliente")
            if any(v is None for v in documento) and (
                self.rol == "Autorizado" or any(v is not None for v in documento)
            ):
                raise ValueError("Indique el tipo y el número del documento revisado")
        elif self.id_cliente is not None or None in (*documento, self.nombre):
            raise ValueError("El tercero requiere tipo, número de documento y nombre")
        return self


DeclaracionOrigenFondos = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=5, max_length=250),
]


# --- CAJ-10: series de billetes ----------


MAX_SERIES_BILLETES = 1_000

Serie = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=20,
        pattern=r"^[A-Za-z0-9]+$",
    ),
]


def normalizar_serie(serie: str) -> str:
    """Forma comparable de una serie: la de `Boveda.BilleteSerie` (sin mayúsculas)."""
    return serie.strip().upper()


class SeriesBilletesRequest(Entrada):
    id_denominacion: IdInt

    cantidad_declarada: Annotated[
        int,
        Field(gt=0, le=MAX_SERIES_BILLETES),
    ]

    series: Annotated[
        list[Serie],
        Field(min_length=1, max_length=MAX_SERIES_BILLETES),
    ]

    @model_validator(mode="after")
    def _series_coherentes(self) -> "SeriesBilletesRequest":
        # Sin distinguir mayúsculas, como `Boveda.BilleteSerie` (intercalación CI).
        if len({normalizar_serie(serie) for serie in self.series}) != len(self.series):
            raise ValueError("Hay series repetidas")

        if len(self.series) != self.cantidad_declarada:
            raise ValueError("La cantidad de series no es igual a la declarada")

        return self


CodigoTipoPropio = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{2,29}$")]
_TIPO_PROPIO = Field(
    default=None,
    description=(
        "Tipo de transacción propio de la cooperativa que se usa (PAR-I04). Sin él, la "
        "operación es la del catálogo común."
    ),
)


class DepositoVentanilla(OperacionVentanilla):
    """CAJ-09. Los campos nuevos son opcionales para no romper el contrato vigente."""

    depositante: DepositanteVentanilla | None = None
    declaracion_origen_fondos: DeclaracionOrigenFondos | None = None
    codigo_tipo_propio: CodigoTipoPropio | None = _TIPO_PROPIO
    # Series de los billetes que exige CAJ_SERIES_DENOMINACIONES, en el mismo acto.
    # Sin piezas la huella idempotente no cambia (se omiten del cuerpo estable).
    piezas: list[SeriesBilletesRequest] = Field(
        default_factory=list,
        max_length=30,
        exclude_if=lambda piezas: not piezas,
        description=(
            "Series de los billetes cuya denominación exige registrarlas según "
            "CAJ_SERIES_DENOMINACIONES (ver denominacionesConSerie de la "
            "prevalidación). Se validan y registran en la misma transacción."
        ),
    )

    @field_serializer("piezas", when_used="json")
    def _serializar_piezas(self, piezas: list[SeriesBilletesRequest]) -> list[dict]:
        """Forma estable para la huella: por denominación y series normalizadas."""
        return [
            {
                **pieza.model_dump(mode="json"),
                "series": sorted(normalizar_serie(serie) for serie in pieza.series),
            }
            for pieza in sorted(piezas, key=lambda pieza: pieza.id_denominacion)
        ]

    @model_validator(mode="after")
    def _declaracion_con_depositante(self) -> "DepositoVentanilla":
        if self.declaracion_origen_fondos is not None and self.depositante is None:
            raise ValueError(
                "La declaración de origen de fondos requiere el depositante"
            )
        return self


class AporteVentanilla(DepositoVentanilla):
    """GOB-I02: el servidor decide el motivo; si el cajero lo envía, debe coincidir."""

    motivo: Literal["NS", "CA"] | None = Field(
        default=None,
        description="Tabla 33 de la SEPS: NS primer aporte del cliente, CA aumento.",
    )
    # Un tipo propio nace de Depósito o Retiro: fuera del contrato del aporte.
    codigo_tipo_propio: SkipJsonSchema[CodigoTipoPropio | None] = None

    @model_validator(mode="after")
    def _sin_tipo_propio(self) -> "AporteVentanilla":
        if self.codigo_tipo_propio is not None:
            raise ValueError("El aporte no admite un tipo de transacción propio.")
        return self


class RetiroVentanilla(OperacionVentanilla):
    id_cliente_presentante: IdInt | None = None
    codigo_tipo_propio: CodigoTipoPropio | None = _TIPO_PROPIO
    tipo_documento_verificado: CodigoTipoDocumento | None = Field(
        default=None,
        description="Tipo del documento que el cajero revisó al presentante.",
    )
    numero_documento_verificado: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=3,
                max_length=20,
                pattern=r"^[A-Za-z0-9]+$",
            ),
        ]
        | None
    ) = Field(
        default=None,
        description=(
            "Número del documento revisado. Debe ser el de quien retira (titular o "
            "autorizado vigente); no se guarda ni se audita."
        ),
    )
    id_redencion: IdInt | None = Field(
        default=None,
        description=(
            "E7-10: paga en efectivo la redención aprobada de esta cuenta de certificados "
            "(E6-09). El monto debe ser el autorizado por pagar."
        ),
    )

    @model_validator(mode="after")
    def _redencion_sin_tipo_propio(self) -> "RetiroVentanilla":
        if self.id_redencion is not None and self.codigo_tipo_propio is not None:
            raise ValueError(
                "El pago de una redención no admite un tipo de transacción propio."
            )
        return self


# Clave interna de la prevalidación: no se guarda ni se busca (no hay idempotencia).
CLAVE_PREVALIDACION = "PREVALIDACIO"


class PrevalidacionVentanilla(Entrada):
    """E7-03/E7-10: los datos del depósito, retiro o aporte que se van a enviar, sin
    registroUnico. El aporte lleva los mismos campos que el depósito."""

    tipo: Literal["Deposito", "Retiro", "Aporte_Certificado"]
    id_cuenta: IdInt
    monto: MontoPositivo
    desglose: DesgloseLista | None = None
    codigo_tipo_propio: CodigoTipoPropio | None = _TIPO_PROPIO
    depositante: DepositanteVentanilla | None = None
    declaracion_origen_fondos: DeclaracionOrigenFondos | None = None
    id_cliente_presentante: IdInt | None = None
    tipo_documento_verificado: CodigoTipoDocumento | None = None
    numero_documento_verificado: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=3,
                max_length=20,
                pattern=r"^[A-Za-z0-9]+$",
            ),
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _campos_del_tipo(self) -> "PrevalidacionVentanilla":
        sin_denominaciones_repetidas(self.desglose)
        de_deposito = (self.depositante, self.declaracion_origen_fondos)
        de_retiro = (
            self.id_cliente_presentante,
            self.tipo_documento_verificado,
            self.numero_documento_verificado,
        )
        ajenos = de_deposito if self.tipo == "Retiro" else de_retiro
        if any(valor is not None for valor in ajenos):
            raise ValueError("Hay campos que no corresponden al tipo de operación")
        if self.tipo == "Aporte_Certificado" and self.codigo_tipo_propio is not None:
            raise ValueError("El aporte no admite un tipo de transacción propio.")
        return self

    def como_operacion(self) -> OperacionVentanilla:
        """La petición que se validaría, con una clave interna que nunca se persiste."""
        datos = self.model_dump(exclude={"tipo"}, exclude_none=True)
        datos["registro_unico"] = CLAVE_PREVALIDACION
        modelo = RetiroVentanilla if self.tipo == "Retiro" else DepositoVentanilla
        return modelo.model_validate(datos)


class ConsultaCuentaDestino(Entrada):
    numero_cuenta_destino: SecretStr = Field(
        repr=False, json_schema_extra={"minLength": 1, "maxLength": 20}
    )

    @field_validator("numero_cuenta_destino", mode="before")
    @classmethod
    def validar_numero(cls, numero: object) -> str:
        if (
            not isinstance(numero, str)
            or not 1 <= len(numero) <= 20
            or numero != numero.strip()
            or not numero.isprintable()
        ):
            raise ValueError("Número de cuenta inválido.")
        return numero


class CuentaDestino(CamelModel):
    titular_enmascarado: str


class RedencionPorPagar(CamelModel):
    id_redencion: int
    monto_autorizado: Money = Field(
        description=(
            "Importe autorizado hoy según E6-09. El pago lo recalcula bajo bloqueo y, si "
            "cambió, responde 422 MONTO_REDENCION_DISTINTO con el monto vigente."
        )
    )


class MotivoAporteVentanilla(CamelModel):
    codigo: Literal["NS", "CA"]
    nombre: str


class CertificadosVentanilla(CamelModel):
    """E7-10: lo que el cajero necesita del resumen E6-09, sin la liquidación ni deudas."""

    estado: str
    minimo_primer_aporte: Money = Field(
        description="Mínimo del primer aporte; aplica mientras la cuenta está PendienteDeposito."
    )
    monto_adicional_permitido: Money | None = Field(
        description=(
            "Tope individual menos el saldo de aportes. Nulo si el capital social contable "
            "cierre no está disponible: el aporte se rechazará con CAPITAL_SOCIAL_NO_DISPONIBLE."
        )
    )
    redencion_por_pagar: RedencionPorPagar | None = Field(
        description="Redención aprobada con importe autorizado por pagar en efectivo."
    )
    motivo: MotivoAporteVentanilla = Field(
        description="Motivo que corresponde al próximo aporte (tabla 33 de la SEPS)."
    )


class TipoPropioVentanilla(CamelModel):
    """Tipo de transacción propio que la cuenta admite en ventanilla (PAR-I04)."""

    codigo: str
    nombre: str
    tipo_base: Literal["Deposito", "Retiro"]


class TransferenciaVentanilla(RetiroVentanilla, ConsultaCuentaDestino):
    # La redención solo se paga en efectivo por el retiro: fuera del contrato de la transferencia.
    id_redencion: SkipJsonSchema[IdInt | None] = None
    codigo_tipo_propio: SkipJsonSchema[CodigoTipoPropio | None] = None

    @model_validator(mode="after")
    def validar_transferencia(self) -> "TransferenciaVentanilla":
        if self.id_cliente_presentante is None:
            raise ValueError("La transferencia requiere identificar al presentante.")
        if self.desglose is not None:
            raise ValueError("La transferencia interna no admite desglose de efectivo.")
        if self.id_redencion is not None:
            raise ValueError("La transferencia no paga redenciones.")
        if self.codigo_tipo_propio is not None:
            raise ValueError(
                "La transferencia no admite un tipo de transacción propio."
            )
        return self


class ResultadoPrevalidacion(CamelModel):
    tipo: Literal["Deposito", "Retiro", "Aporte_Certificado"]
    monto: Money
    comision: Money
    total: Money = Field(
        description="Monto más comisión en retiros; el monto en depósitos."
    )
    requiere_autorizacion: bool = Field(
        description="Supera el umbral de segunda persona: el envío responderá 202."
    )
    activa_cuenta: bool = Field(
        description="El depósito o aporte activará la cuenta pendiente."
    )
    saldo_disponible: Money | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description="Solo en retiros, para mostrar el disponible antes de enviar.",
    )
    denominaciones_con_serie: list[int] | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description=(
            "Depósito o aporte: denominaciones del desglose que exigen serie según "
            "CAJ_SERIES_DENOMINACIONES vigente en la agencia. El envío debe traer una "
            "pieza por cada una."
        ),
    )


# Campos agregados después de que existieran reintentos y solicitudes guardados: si no
# vienen, no entran en la huella, para que un reintento anterior siga siendo idéntico.
CAMPOS_OPCIONALES_HUELLA = (
    "depositante",
    "declaracion_origen_fondos",
    "tipo_documento_verificado",
    "numero_documento_verificado",
    "motivo",
    "codigo_tipo_propio",
)


def peticion_estable(datos: OperacionVentanilla) -> dict:
    contenido = datos.model_dump(mode="json")
    for campo in CAMPOS_OPCIONALES_HUELLA:
        if contenido.get(campo, "") is None:
            del contenido[campo]
    contenido["monto"] = f"{datos.monto:.2f}"
    return contenido


class SeriesRegistradas(CamelModel):
    id_denominacion: int
    cantidad: int = Field(description="Series registradas de esa denominación.")


class CertificadoComprobante(CamelModel):
    id_certificado: int
    numero: str


class Comprobante(CamelModel):
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str | None = None
    nombre_tipo_propio: str | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description="Nombre del tipo de transacción propio con el que se registró.",
    )
    estado: str
    codigo_respuesta: str
    descripcion_respuesta: str | None = None
    monto: Money | None = None
    comision: Money | None = None
    saldo_disponible: Money | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description="Saldo omitido en comprobantes de depósito.",
    )
    denominaciones: list[Desglose] | None = None
    fecha_hora_sistema: FechaHoraEc | None = None
    numero_autorizacion: str | None = None
    denominaciones_con_serie: list[int] | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description=(
            "Depósito o aporte: denominaciones del desglose que exigían serie "
            "(CAJ-10), según CAJ_SERIES_DENOMINACIONES."
        ),
    )
    series_registradas: list[SeriesRegistradas] | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description=(
            "Series registradas en el mismo acto, por denominación. Presente junto con "
            "denominacionesConSerie."
        ),
    )
    series_pendientes: list[int] | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description=(
            "Denominaciones de denominacionesConSerie sin series registradas. Vacía en "
            "toda operación registrada en el acto. Si falta y hay denominacionesConSerie, "
            "es un comprobante anterior al registro en el acto: sus series se registran "
            "con POST /caja/depositos/{idTransaccion}/series."
        ),
    )
    excedente_limite_efectivo: Money | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description=(
            "Depósito aceptado que deja la ventanilla sobre su límite: "
            "monto a devolver a la bóveda."
        ),
    )
    certificado: CertificadoComprobante | None = Field(
        default=None,
        exclude_if=lambda valor: valor is None,
        description="Certificado emitido por el aporte (GOB-I02).",
    )
