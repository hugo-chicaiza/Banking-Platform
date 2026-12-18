from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from app.core.api.schemas import CamelModel, Money, ValidarDecimal

# CON-01 / CON-02 · Fecha contable


class FechaContable(CamelModel):
    """Una fila del calendario contable (Contabilidad.FechaContable)."""

    id_fecha_contable: int
    fecha: date
    es_dia_contable: bool
    es_feriado: bool
    es_fin_de_semana: bool
    hora_corte: time  # se serializa como HH:mm:ss


class EstadoApertura(CamelModel):
    """Inicio de la contabilidad (E4-08). `requerida`: las operaciones de dinero
    responden 409 APERTURA_REQUERIDA."""

    asiento_registrado: bool
    inicio_confirmado: bool
    requerida: bool


# CON-03 · Plan de cuentas (CUC)


class CuentaContable(CamelModel):
    """Una cuenta del plan de cuentas (Contabilidad.CuentasContables)."""

    id_cuenta_contable: int
    codigo_cuenta: str
    nombre_cuenta: str
    naturaleza: str  # "DEUDORA" o "ACREEDORA"
    tipo_cuenta: str
    id_cuenta_superior: int | None  # None en las cuentas de primer nivel
    es_imputable: bool  # solo las imputables reciben movimientos
    solo_automatica: bool
    saldo: Money
    estado: str


# CON-04 / CON-05 · Asientos contables

INT32_MAX = 2_147_483_647
INT64_MAX = 9_223_372_036_854_775_807  # bigint (IdTransaccion)


# #206 · Alta, edición, estado y baja de cuentas contables (contrato)
# Tamaños tomados de la base de desarrollo: CodigoCuenta varchar(30), solo dígitos
# en los datos actuales; NombreCuenta varchar(150).

CodigoCuenta = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,30}$")]
NombreCuenta = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]


class CuentaContableCrear(CamelModel):
    """Alta de una cuenta. El código debe empezar con el del padre (422
    CODIGO_NO_CORRESPONDE_AL_PADRE); la naturaleza y el tipo salen del padre."""

    model_config = ConfigDict(extra="forbid")

    codigo_cuenta: CodigoCuenta
    nombre_cuenta: NombreCuenta
    id_cuenta_superior: Annotated[int, Field(strict=True, ge=1, le=INT32_MAX)]
    es_imputable: Annotated[bool, Field(strict=True)]


class CuentaContableEditar(CamelModel):
    """Solo el nombre es editable; el código y la jerarquía no cambian."""

    model_config = ConfigDict(extra="forbid")

    nombre_cuenta: NombreCuenta


class CuentaContableEstado(CamelModel):
    """Mismos textos que publica CON-03 a partir del bit Estado."""

    model_config = ConfigDict(extra="forbid")

    estado: Literal["Activo", "Inactivo"]


class MovimientoAsiento(CamelModel):
    """Una línea del asiento (Contabilidad.MovimientosContables).

    En un asiento manual sin contabilizar es una línea del borrador
    (Contabilidad.AsientoManualLinea): `idMovimientoContable` es el id de esa línea e
    `idTransaccion` va en null.
    """

    id_movimiento_contable: int
    id_cuenta_contable: int
    codigo_cuenta: str
    tipo_movimiento: str  # "DEBITO" o "CREDITO"
    monto: Money
    id_transaccion: int | None
    id_agencia: str | None
    glosa: str | None = Field(
        default=None,
        description="Descripción de la línea en un asiento manual (#456); null si no se "
        "escribió o si el asiento es automático o un reverso.",
    )


class DocumentoSoporte(CamelModel):
    """Documento que respalda el asiento manual (#456), por ejemplo Factura
    001-001-000012345. El tipo es texto libre: no hay un catálogo definido."""

    model_config = ConfigDict(extra="forbid")

    tipo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
    ]
    numero: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
    ]


class Asiento(CamelModel):
    """Cabecera de Contabilidad.AsientoContable con su detalle.

    En CON-04 `detalle` va vacío; el detalle completo se pide a CON-05. Un asiento
    manual sin contabilizar tiene la cabecera en 0/0: sus totales y su detalle salen
    de las líneas del borrador (pueden no cuadrar hasta enviarlo).
    """

    id_asiento_contable: int
    numero_asiento: str
    fecha_asiento: date
    id_tipo_asiento: int
    origen: str
    concepto: str
    total_debito: Money
    total_credito: Money
    estado: str
    id_asiento_reversion: int | None
    id_agencia: str
    detalle: list[MovimientoAsiento]


class AsientoDetalle(Asiento):
    """CON-05: el asiento con su detalle y su trazabilidad (#456).

    Las fechas van en hora de Ecuador, sin zona. Los campos de aprobación van en null
    en los asientos automáticos y en los manuales sin contabilizar.
    """

    id_usuario_registro: int
    nombre_usuario_registro: str | None
    fecha_hora_registro: datetime
    id_usuario_aprobacion: int | None
    nombre_usuario_aprobacion: str | None
    fecha_hora_aprobacion: datetime | None
    documento_soporte: DocumentoSoporte | None


class PageAsiento(CamelModel):
    """Página de CON-04. `total` cuenta todo lo filtrado (para paginar); `cantidad` y
    los totales del periodo (#452) cubren todas las páginas y no cuentan los ANULADO."""

    items: list[Asiento]
    page: int
    page_size: int
    total: int
    cantidad: int
    total_debito_periodo: Money
    total_credito_periodo: Money


# E4-04 (#383) · Asientos manuales con aprobación y reverso (contrato)
# Tamaños tomados de la base de desarrollo: AsientoContable.Concepto varchar(500),
# IdAgencia char(3); MovimientosContables.Monto decimal(18,2) con CHECK Monto > 0 y
# TipoMovimiento DEBITO/CREDITO. El concepto se limita a 200 (provisional).
# El borrador puede guardarse incompleto: "al menos dos líneas y débitos = créditos"
# se validan al enviarlo; cuentas activas e imputables, agencia y día y mes abiertos,
# al guardar y otra vez al enviar.

MAX_CONCEPTO_ASIENTO = 200
MAX_MOTIVO_ASIENTO = 300
MAX_GLOSA_LINEA = 200
MAX_LINEAS_ASIENTO = 100  # provisional: tope del cuerpo, no regla contable

ConceptoAsiento = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_CONCEPTO_ASIENTO
    ),
]
MotivoAsiento = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_MOTIVO_ASIENTO
    ),
]
GlosaLinea = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_GLOSA_LINEA),
]
MontoLinea = Annotated[
    Money,
    Field(
        gt=0,
        max_digits=18,
        decimal_places=2,
        description="Mayor que 0, con hasta 2 decimales (decimal(18,2)).",
    ),
    ValidarDecimal,
]


class LineaAsientoManual(CamelModel):
    """Una línea del borrador; la cuenta se valida (activa, imputable, no solo
    automática) al guardar y al enviar el asiento."""

    model_config = ConfigDict(extra="forbid")

    id_cuenta_contable: Annotated[int, Field(strict=True, ge=1, le=INT32_MAX)]
    tipo_movimiento: Literal["DEBITO", "CREDITO"]
    monto: MontoLinea
    glosa: GlosaLinea | None = None


class AsientoManual(CamelModel):
    """Cuerpo de POST /asientos y PUT /asientos/{idAsiento}: el borrador completo.

    PUT reemplaza todo: si no trae `documentoSoporte` o la `glosa` de una línea, se quitan,
    y si no trae `tipo`, queda MANUAL. APERTURA registra los saldos iniciales (#386).
    """

    model_config = ConfigDict(extra="forbid")

    concepto: ConceptoAsiento
    id_agencia: Annotated[str, StringConstraints(pattern=r"^[0-9]{3}$")]
    lineas: Annotated[list[LineaAsientoManual], Field(max_length=MAX_LINEAS_ASIENTO)]
    documento_soporte: DocumentoSoporte | None = None
    tipo: Literal["MANUAL", "APERTURA"] = "MANUAL"


class AsientoManualCreado(CamelModel):
    """201 de POST /asientos: el asiento queda en BORRADOR."""

    id_asiento_contable: int


class MotivoAsientoManual(CamelModel):
    """Cuerpo de la anulación de un borrador y del reverso de un asiento manual."""

    model_config = ConfigDict(extra="forbid")

    motivo: MotivoAsiento


# E4-06 (#384) · Cierre diario


class PasoCierre(CamelModel):
    """Resultado de una verificación del cierre. NO_DISPONIBLE: la vista o tabla que
    usa no existe en esta base; se informa y no bloquea."""

    codigo: str
    nombre: str
    estado: Literal["OK", "FALLIDO", "NO_DISPONIBLE"]
    cantidad: int | None
    detalle: str


class CierrePendiente(CamelModel):
    """GET /cierres-diarios/pendiente: el día que toca cerrar y sus verificaciones.

    `fecha` es None si no hay día por cerrar (todos los días contables anteriores al
    vigente ya están cerrados). En el primer cierre (`primerCierre`) se propone el
    primer día contable del mes anterior al vigente (si ese mes no está ABIERTO, el del
    mes vigente; si tampoco, el último anterior al vigente); se puede cerrar cualquier
    día pasado, pero los anteriores al primer cierre ya no se cierran y su mes no podrá
    cerrarse.
    """

    fecha: date | None
    id_fecha_contable: int | None
    primer_cierre: bool
    ultimo_cerrado: date | None
    puede_cerrar: bool
    pasos: list[PasoCierre]


class CierreDiarioCrear(CamelModel):
    """Cuerpo de POST /cierres-diarios: el día contable que se cierra."""

    model_config = ConfigDict(extra="forbid")

    fecha: date


class CierreDiario(CamelModel):
    """201 de POST /cierres-diarios: el día quedó CERRADO."""

    id_fecha_contable: int
    fecha: date
    estado: Literal["CERRADO"]
    fecha_cierre: datetime
    numero_asientos: int
    total_debitos: Money
    total_creditos: Money
    pasos: list[PasoCierre]


# E4-07 (#385) · Cierre mensual


class SolicitudCierreMensual(CamelModel):
    """La solicitud CON-CIERRE-MENSUAL en curso (Pendiente o Aprobada)."""

    id_solicitud: int
    estado: str
    fecha_solicitud: datetime


class CierreMensual(CamelModel):
    """GET /periodos/{anio}/{mes}/cierre: el mes y sus precondiciones.

    `pasos` va vacío si el mes ya está cerrado. `puedeSolicitar` es falso si el mes
    está cerrado, alguna precondición falló o ya hay una solicitud en curso.
    """

    anio: int
    mes: int
    estado: Literal["ABIERTO", "CERRADO"]
    fecha_cierre: datetime | None
    puede_solicitar: bool
    pasos: list[PasoCierre]
    solicitud: SolicitudCierreMensual | None


# E4-09 (#506) · Seguro de Depósitos


class AsientoRegistrado(CamelModel):
    """Un asiento ya registrado por el paso del mes (clave de evento del mes)."""

    id_asiento: int
    numero_asiento: str
    estado: str


class NoCubiertoCuenta(CamelModel):
    """No cubiertos de una pareja de cuentas contables (la de no cubiertos y su
    contrapartida, según el subproducto de cada depósito). Cada pareja tiene su asiento."""

    id_cuenta_no_cubierto: int
    id_cuenta_contra: int
    total: Money
    saldo_anterior: Money
    ajuste: Money
    asiento: AsientoRegistrado | None


class SeguroDepositosMes(CamelModel):
    """GET /periodos/{anio}/{mes}/seguro-depositos: el cálculo del mes, sin escribir.

    Saldos al final de `fechaCorte` (el último día contable del mes). Las tasas son
    porcentajes anuales; la prima del mes es base x tasa / 100 / 12. `ajusteNoCubierto`
    es la diferencia contra el saldo contable de no cubiertos antes del mes: positivo
    aumenta, negativo disminuye; `noCubiertosPorCuenta` lo detalla por cuenta contable.
    Los asientos son null hasta que el cierre diario del último día contable del mes
    los registre (paso SEGURO_DEPOSITOS).
    """

    anio: int
    mes: int
    fecha_corte: date
    tasa_prima_fija: Money
    tasa_prima_variable: Money
    cobertura: Money
    base: Money
    clientes: int
    cuentas: int
    prima_fija: Money
    prima_variable: Money
    prima_total: Money
    clientes_no_cubiertos: int
    total_no_cubierto: Money
    saldo_no_cubierto_anterior: Money
    ajuste_no_cubierto: Money
    no_cubiertos_por_cuenta: list[NoCubiertoCuenta]
    asiento_prima: AsientoRegistrado | None


# E4-02 (#453, #454) · Libro mayor y balance de comprobación


class MovimientoMayor(CamelModel):
    """Una línea del mayor con el saldo acumulado tras ella (signo de la cuenta)."""

    fecha_asiento: date
    id_asiento_contable: int
    numero_asiento: str
    concepto: str
    codigo_cuenta: str
    tipo_movimiento: str
    monto: Money
    saldo_acumulado: Money
    id_agencia: str | None


class MayorCuenta(CamelModel):
    """Mayor de una cuenta (o de un grupo con todas sus descendientes) en un rango.
    saldoInicial + débitos − créditos (deudora) = saldoFinal."""

    id_cuenta_contable: int
    codigo_cuenta: str
    nombre_cuenta: str
    naturaleza: str
    es_grupo: bool
    fecha_desde: date
    fecha_hasta: date
    id_agencia: str | None
    saldo_inicial: Money
    total_debito: Money
    total_credito: Money
    saldo_final: Money
    page: int
    page_size: int
    total: int
    movimientos: list[MovimientoMayor]


class CuentaBalance(CamelModel):
    id_cuenta_contable: int
    codigo_cuenta: str
    nombre_cuenta: str
    naturaleza: str
    nivel: int
    saldo_inicial: Money
    debitos: Money
    creditos: Money
    saldo_final: Money


class TotalesBalance(CamelModel):
    """Débitos y créditos del rango y la ecuación contable al cierre del rango:
    activo = pasivo + patrimonio + resultado (ingresos − gastos)."""

    debitos: Money
    creditos: Money
    activo: Money
    pasivo: Money
    patrimonio: Money
    ingresos: Money
    gastos: Money
    resultado: Money
    cuadra: bool


class BalanceComprobacion(CamelModel):
    fecha_desde: date
    fecha_hasta: date
    id_agencia: str | None
    nivel: int
    cuentas: list[CuentaBalance]
    totales: TotalesBalance


# ---------------------------------------------------------------------------
# E2-04 (#373) · Tipos de asiento y conceptos contables (contrato)
# ---------------------------------------------------------------------------

EstadoCatalogo = Literal["Activo", "Inactivo"]
NombreTipoAsiento = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
DescripcionTipoAsiento = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
]
CodigoConcepto = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,29}$")]
DetalleConcepto = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


_ESTADO_CONCEPTO = (
    "Inactivo impide crear plantillas nuevas con el concepto; no afecta las existentes "
    "ni los asientos automáticos."
)


def _al_menos_un_campo(modelo: CamelModel) -> None:
    # null cuenta como no enviado: no hay nada que cambiar
    if all(getattr(modelo, campo) is None for campo in type(modelo).model_fields):
        raise ValueError("Indique al menos un campo para cambiar.")


class TipoAsiento(CamelModel):
    """Un tipo de asiento. Los define el software: cada uno corresponde a una operación
    del código y no se crean desde la API. El contador solo los activa o desactiva,
    cambia su nombre y descripción y, en los manuales, decide si requieren aprobación."""

    id_tipo_asiento: int
    codigo: str
    nombre: str
    descripcion: str
    es_manual: bool
    origen: Literal["MANUAL", "AUTOMATICO"] = Field(
        description="MANUAL si lo registra una persona (esManual); AUTOMATICO si lo "
        "genera una operación."
    )
    modulo: str | None = Field(
        description="Módulo cuya operación genera el tipo (Caja, ATM, Creditos, "
        "Cuentas, Contabilidad); null mientras no esté asignado."
    )
    requiere_aprobacion: bool = Field(
        description="Solo en tipos manuales: el asiento debe pasar por aprobación "
        "(E0-08) antes de contabilizarse. En los automáticos es siempre false. Por "
        "ahora solo se guarda: los asientos manuales pasan siempre por aprobación; el "
        "flujo sin aprobación va en otro issue."
    )
    tiene_plantilla_vigente: bool = Field(
        description="Tiene una plantilla aprobada que no venció (vigente o programada) "
        "o una plantilla de bóveda: si es automático, no se puede desactivar."
    )
    estado: EstadoCatalogo


class TipoAsientoEditar(CamelModel):
    """Cambios a un tipo existente; al menos un campo. El código, si es manual y el
    módulo no se editan."""

    model_config = ConfigDict(extra="forbid")

    nombre: NombreTipoAsiento | None = None
    descripcion: DescripcionTipoAsiento | None = None
    estado: EstadoCatalogo | None = None
    requiere_aprobacion: Annotated[bool, Field(strict=True)] | None = Field(
        default=None,
        description="true solo se acepta en tipos manuales; false se acepta siempre.",
    )

    @model_validator(mode="after")
    def _algun_cambio(self) -> "TipoAsientoEditar":
        _al_menos_un_campo(self)
        return self


class ConceptoContable(CamelModel):
    """Un concepto contable: catálogo libre con que se clasifican los asientos."""

    id_concepto_contable: int
    codigo: str
    detalle: str
    estado: EstadoCatalogo = Field(description=_ESTADO_CONCEPTO)
    tiene_asientos: bool = Field(
        description="Ya lo usa algún asiento: no se elimina, solo se desactiva."
    )


class ConceptoContableCrear(CamelModel):
    """Alta de un concepto; nace Activo. El código es único y no cambia después."""

    model_config = ConfigDict(extra="forbid")

    codigo: CodigoConcepto
    detalle: DetalleConcepto


class ConceptoContableEditar(CamelModel):
    """Cambios a un concepto; al menos un campo. Un concepto no se elimina: se
    desactiva con estado Inactivo."""

    model_config = ConfigDict(extra="forbid")

    detalle: DetalleConcepto | None = None
    estado: EstadoCatalogo | None = Field(default=None, description=_ESTADO_CONCEPTO)

    @model_validator(mode="after")
    def _algun_cambio(self) -> "ConceptoContableEditar":
        _al_menos_un_campo(self)
        return self
