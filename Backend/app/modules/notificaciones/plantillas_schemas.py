"""Contratos de plantillas y preferencias (NOT-I02)."""

import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.modules.notificaciones.modelos import Canal, Categoria, unidades
from app.modules.notificaciones.plantillas import Segmento
from app.modules.notificaciones.preferencias import Accion, Medio, Otorgante, TipoEnvio

EstadoVersion = Literal["Borrador", "EnAprobacion", "Aprobada", "Descartada"]
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029]")


def _limpio(valor: str) -> str:
    valor = valor.replace("\r\n", "\n").strip()
    if not valor or _CONTROL.search(valor):
        raise ValueError("El texto no es válido.")
    return valor


def _una_linea(valor: str) -> str:
    valor = _limpio(valor)
    if "\n" in valor:
        raise ValueError("El asunto va en una sola línea.")
    return valor


def _cabe(maximo: int) -> AfterValidator:
    """`max_length` cuenta caracteres; la columna, unidades UTF-16."""

    def comprobar(valor: str) -> str:
        if unidades(valor) > maximo:
            raise ValueError(f"El texto supera los {maximo} caracteres.")
        return valor

    return AfterValidator(comprobar)


Asunto = Annotated[
    str, Field(min_length=1, max_length=150), AfterValidator(_una_linea), _cabe(150)
]
Cuerpo = Annotated[
    str, Field(min_length=1, max_length=2000), AfterValidator(_limpio), _cabe(2000)
]
CodigoEvento = Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,40}$")]
Importe = Annotated[
    Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
]


class VariableItem(CamelModel):
    nombre: str
    descripcion: str
    ejemplo: str


class EventoPlantilla(CamelModel):
    codigo: str
    nombre: str
    categoria: Categoria
    obligatorio: bool
    variables: list[VariableItem]


class CatalogoPlantillas(CamelModel):
    eventos: list[EventoPlantilla]
    canales: list[Canal]
    tipos_cliente: list[Segmento]
    max_sms: int
    max_adjuntos: int


class AdjuntoItem(CamelModel):
    id_adjunto: int
    nombre: str
    tamano: int


class VersionItem(CamelModel):
    id_version: int
    id_plantilla: int
    numero: int
    estado: EstadoVersion
    vigente: bool
    asunto: str
    cuerpo: str
    vigencia_desde: date | None
    vigencia_hasta: date | None
    inicio_utc: datetime | None
    fin_utc: datetime | None
    motivo_rechazo: str | None
    creado_por: str
    creado_utc: datetime
    aprobado_por: str | None
    aprobado_utc: datetime | None
    # Solo quien creó el borrador lo edita y lo envía a aprobar
    es_propia: bool
    adjuntos: list[AdjuntoItem]


class PlantillaItem(CamelModel):
    id_plantilla: int
    evento: str
    canal: Canal
    tipo_cliente: Segmento
    # Lo que rige ahora y lo que está en preparación
    version_vigente: int | None
    version_abierta: int | None
    estado_abierta: EstadoVersion | None


class PlantillaDetalle(PlantillaItem):
    versiones: list[VersionItem]
    # Lo que se pide en `antesDe` para ver las anteriores; nulo si no hay más
    antes_de: int | None


class _Texto(CamelModel):
    model_config = ConfigDict(extra="forbid")

    asunto: Asunto
    cuerpo: Cuerpo


class _Contenido(_Texto):
    vigencia_desde: date | None = None
    vigencia_hasta: date | None = None

    @model_validator(mode="after")
    def _orden(self) -> Self:
        if (
            self.vigencia_desde
            and self.vigencia_hasta
            and self.vigencia_hasta < self.vigencia_desde
        ):
            raise ValueError("La vigencia termina antes de empezar.")
        return self


class VersionNueva(_Contenido):
    evento: CodigoEvento
    canal: Canal
    tipo_cliente: Segmento


class VersionEdicion(_Contenido):
    pass


class VistaPreviaEntrada(_Texto):
    evento: CodigoEvento
    canal: Canal


class VistaPrevia(CamelModel):
    asunto: str
    cuerpo: str
    # Lo que impediría guardar o aprobar este texto
    observaciones: list[str]


# --- Preferencias ------------------------------------------------------------------


class SuscripcionEstado(CamelModel):
    tipo: TipoEnvio
    activa: bool
    ultima_accion: Accion | None
    acciones: list[Accion]


class SuscripcionRegistro(CamelModel):
    tipo: TipoEnvio
    accion: Accion
    medio: Medio
    referencia: str | None
    version_texto: str | None
    otorgante: Otorgante | None
    registrado_utc: datetime


class AvisoObligatorio(CamelModel):
    evento: str
    nombre: str


class Preferencias(CamelModel):
    id_cliente: int
    cliente: str
    canales: list[Canal]
    hora_desde: time | None
    hora_hasta: time | None
    monto_minimo: Money | None
    # Opaca: se devuelve al guardar para no pisar un cambio de otra persona
    version: str
    suscripciones: list[SuscripcionEstado]
    historial: list[SuscripcionRegistro]
    obligatorios: list[AvisoObligatorio]


class PreferenciasEdicion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    # Para no recibir nada está la baja, que deja constancia
    canales: list[Canal] = Field(min_length=1, max_length=4)
    hora_desde: time | None = None
    hora_hasta: time | None = None
    monto_minimo: Importe | None = None
    # La que se leyó. Sin ella se guarda sin comparar
    version: Annotated[str, Field(min_length=1, max_length=64)] | None = None

    @model_validator(mode="after")
    def _horario(self) -> Self:
        if (self.hora_desde is None) != (self.hora_hasta is None):
            raise ValueError("Indique las dos horas o ninguna.")
        if self.hora_desde is not None and self.hora_desde == self.hora_hasta:
            raise ValueError("Las horas no pueden ser iguales.")
        for hora in (self.hora_desde, self.hora_hasta):
            if hora is not None and (hora.tzinfo or hora.second or hora.microsecond):
                raise ValueError("Indique hora y minutos.")
        if len(set(self.canales)) != len(self.canales):
            raise ValueError("Hay canales repetidos.")
        return self


class SuscripcionNueva(CamelModel):
    model_config = ConfigDict(extra="forbid")

    tipo: TipoEnvio
    accion: Accion
    medio: Medio
    referencia: (
        Annotated[str, Field(max_length=100), AfterValidator(_una_linea), _cabe(100)]
        | None
    ) = None
    # Solo en una autorización comercial; al confirmar rige la versión ya aceptada
    version_texto: (
        Annotated[str, Field(max_length=80), AfterValidator(_una_linea), _cabe(80)]
        | None
    ) = None
    otorgante: Otorgante | None = None

    @model_validator(mode="after")
    def _autorizacion(self) -> Self:
        comercial = self.tipo == "COMERCIAL"
        if self.version_texto and not (comercial and self.accion == "ALTA"):
            raise ValueError("La versión del texto va solo al autorizar.")
        if self.otorgante and not (
            comercial and self.accion in ("ALTA", "CONFIRMACION")
        ):
            raise ValueError("Quién autoriza va solo en una autorización.")
        return self


class SimulacionEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")

    evento: CodigoEvento
    monto: Importe | None = None


class SimulacionAviso(CamelModel):
    se_envia: bool
    obligatorio: bool
    motivo: str | None
    canales: list[Canal]
    proximo_utc: datetime | None
