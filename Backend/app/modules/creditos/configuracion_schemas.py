from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, model_validator

from app.core.api.schemas import CamelModel, ValidarDecimal
from app.modules.creditos.schemas import SistemaAmortizacion

Clase = Literal[
    "tasas",
    "seguros",
    "impuestos",
    "condiciones",
    "niveles",
    "categorias",
    "recargos",
    "bandas",
    "escalamientos",
    "aprobadores",
]
POR_SUBPRODUCTO = frozenset({"tasas", "seguros", "impuestos", "condiciones"})
POR_OPCION_TIPO = frozenset(
    {"niveles", "categorias", "recargos", "bandas", "escalamientos"}
)
Criterio = Literal[
    "RIESGO_ALTO",
    "RIESGO_MEDIO",
    "PEP",
    "SIN_GARANTIA",
    "OFICINA",
    "SUJETO_CUPO",
    "VINCULADO",
]
Organo = Literal["ConsejoAdministracion", "Gerencia"]
Monto = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2), ValidarDecimal]
Porcentaje = Annotated[Decimal, Field(ge=0, le=100, decimal_places=4), ValidarDecimal]
TasaNominal = Annotated[Decimal, Field(ge=0, le=1, decimal_places=4), ValidarDecimal]
Plazo = Annotated[int, Field(strict=True, ge=1, le=600)]
Dias = Annotated[int, Field(ge=0, le=32767)]
Id = Annotated[int, Field(gt=0, le=2147483647)]


# Suma mínima de las ponderaciones, además de las firmas. Sin ella bastan las firmas
PonderacionRequerida = Annotated[
    Annotated[int, Field(ge=1, le=32767)] | None,
    Field(exclude_if=lambda valor: valor is None),
]


class Fila(CamelModel):
    model_config = ConfigDict(extra="forbid")


class Tasa(Fila):
    monto_minimo: Monto = Decimal(0)
    monto_maximo: Monto | None = None
    plazo_minimo_meses: Plazo = 1
    plazo_maximo_meses: Plazo
    tasa_nominal_anual: TasaNominal


class Rubro(Fila):
    codigo: str = Field(pattern=r"^[A-Z0-9_-]{1,15}$")
    nombre: str = Field(min_length=1, max_length=80)
    tipo_calculo: Literal["Porcentaje", "ValorFijo", "Fijo"]
    valor: Annotated[
        Decimal, Field(ge=0, max_digits=18, decimal_places=4), ValidarDecimal
    ]
    id_cuenta_contable: Id
    obligatorio: bool = True

    @model_validator(mode="after")
    def rango_porcentual(self):
        if self.tipo_calculo == "Porcentaje" and self.valor > 100:
            raise ValueError("El porcentaje no puede exceder 100.")
        return self


class SeguroConfigurado(Rubro):
    monto_desde: Monto | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )
    monto_hasta: Monto | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )


class Condiciones(Fila):
    plazo_minimo_meses: Plazo
    plazo_maximo_meses: Plazo
    sistemas_amortizacion: list[SistemaAmortizacion] = Field(min_length=1, max_length=2)
    frecuencia: Literal["Mensual"] = "Mensual"
    dias_gracia_mora: Dias
    garante_personal: Literal["NO_EXIGIDO", "SIEMPRE", "CONDICIONAL"] | None = None
    garante_monto_desde: Annotated[Monto, Field(gt=0)] | None = None
    garante_cuota_capacidad_desde: Annotated[Porcentaje, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def validar_umbrales_garante(self):
        tiene_umbral = (
            self.garante_monto_desde is not None
            or self.garante_cuota_capacidad_desde is not None
        )
        if tiene_umbral != (self.garante_personal == "CONDICIONAL"):
            raise ValueError(
                "La modalidad condicional requiere al menos un umbral. Las demás no admiten umbrales."
            )
        return self

    def exige_garante(self, monto: Decimal, cuota: Decimal, capacidad: Decimal) -> bool:
        return self.garante_personal == "SIEMPRE" or (
            self.garante_personal == "CONDICIONAL"
            and (
                (
                    self.garante_monto_desde is not None
                    and monto >= self.garante_monto_desde
                )
                or (
                    self.garante_cuota_capacidad_desde is not None
                    and cuota * 100 >= capacidad * self.garante_cuota_capacidad_desde
                )
            )
        )


def _ponderacion_cubre_firmas(fila: "Nivel | Escalamiento") -> None:
    if (
        fila.ponderacion_requerida is not None
        and fila.ponderacion_requerida < fila.aprobaciones_requeridas
    ):
        raise ValueError("La ponderación requerida no puede ser menor que las firmas.")


class Nivel(Fila):
    monto_desde: Monto
    monto_hasta: Monto | None = None
    nivel_jerarquia_minimo: Annotated[int, Field(ge=1, le=32767)]
    aprobaciones_requeridas: Annotated[int, Field(ge=1, le=255)] = 1
    ponderacion_requerida: PonderacionRequerida = None

    @model_validator(mode="after")
    def ponderacion_cubre_firmas(self):
        _ponderacion_cubre_firmas(self)
        return self


class Escalamiento(Fila):
    """Nivel y firmas mínimos cuando la operación cumple el criterio."""

    criterio: Criterio
    nivel_jerarquia_minimo: Annotated[int, Field(ge=1, le=32767)]
    aprobaciones_requeridas: Annotated[int, Field(ge=1, le=255)] = 1
    ponderacion_requerida: PonderacionRequerida = None
    id_agencia: Annotated[str, Field(pattern=r"^\d{3}$")] | None = None
    monto_desde: Monto | None = None

    @model_validator(mode="after")
    def agencia_solo_por_oficina(self):
        if (self.criterio == "OFICINA") != (self.id_agencia is not None):
            raise ValueError("La agencia corresponde al criterio OFICINA.")
        _ponderacion_cubre_firmas(self)
        return self


class Aprobador(Fila):
    id_usuario: Id
    nivel_jerarquia: Annotated[int, Field(ge=1, le=32767)]
    # Cuánto suma su firma; nunca reemplaza a la de otra persona
    ponderacion: Annotated[int, Field(ge=1, le=255)] = 1
    organo: Organo | None = None
    monto_maximo: Annotated[Monto, Field(gt=0)] | None = None
    # Estatuto, reglamento o resolución que fija el tope
    sustento: Annotated[str, Field(min_length=3, max_length=250)] | None = None

    @model_validator(mode="after")
    def tope_con_sustento(self):
        if (self.monto_maximo is None) != (self.sustento is None):
            raise ValueError("El tope y su sustento se registran juntos.")
        if self.organo == "Gerencia" and self.monto_maximo is None:
            raise ValueError("La Gerencia requiere tope y sustento.")
        return self


class Categoria(Fila):
    dias_desde: Dias
    dias_hasta: Dias | None = None
    categoria: str = Field(pattern=r"^[A-Z][A-Z0-9]{0,2}$")
    porcentaje_provision: Porcentaje


class Recargo(Fila):
    dias_desde: Dias
    dias_hasta: Dias | None = None
    recargo_sobre_tasa: Porcentaje


class Banda(Fila):
    estado_cartera: Literal["PorVencer", "NoDevenga", "Vencida"]
    dias_desde: Dias
    dias_hasta: Dias | None = None
    nombre: str = Field(min_length=1, max_length=40)


MODELOS: dict[Clase, type[Fila]] = {
    "tasas": Tasa,
    "seguros": SeguroConfigurado,
    "impuestos": Rubro,
    "condiciones": Condiciones,
    "niveles": Nivel,
    "categorias": Categoria,
    "recargos": Recargo,
    "bandas": Banda,
    "escalamientos": Escalamiento,
    "aprobadores": Aprobador,
}


class CambioConfiguracion(Fila):
    vigencia_desde: date
    filas: list[dict[str, object]] = Field(max_length=100)
    motivo: str = Field(min_length=3, max_length=250)


class CambioPolitica(Fila):
    valor: str = Field(strict=True, max_length=500)
    vigencia_desde: date


class VersionConfiguracion(CamelModel):
    id_configuracion: int
    vigencia_desde: date
    vigencia_hasta: date | None
    por_confirmar: bool
    creado_por: str | None
    id_solicitud: int | None
    filas: list[dict[str, object]]


class Configuracion(CamelModel):
    fecha_consulta: date
    versiones: list[VersionConfiguracion]
    base_heredada: list[dict[str, object]] | None
    base_por_confirmar: bool = False


class ParametroPolitica(CamelModel):
    clave: str
    descripcion: str
    tipo_dato: str
    unidad: str | None
    id_parametro: int | None
    vigencia_desde: date | None
    vigencia_hasta: date | None
    valor: str | None
    id_solicitud: int | None
    por_confirmar: bool


class Politica(CamelModel):
    fecha_consulta: date
    fecha_contable: date
    parametros: list[ParametroPolitica]
