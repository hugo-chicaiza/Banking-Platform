"""E10-02: terminales de cajero automático y sus gavetas (ATM-10 a ATM-13)."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints

from app.core.api.schemas import CamelModel

INT32_MAX = 2147483647

# A activo · I fuera de servicio · M mantenimiento · R retirado (final; sin efectivo en gavetas).
EstadoTerminal = Literal["A", "I", "M", "R"]
TipoTerminal = Literal["ATM", "Kiosco", "POS"]
Texto200 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class _Entrada(CamelModel):
    model_config = ConfigDict(extra="forbid", validate_by_name=False)


class ATMTerminal(CamelModel):
    id_atm: int = Field(alias="idATM")
    codigo_atm: str = Field(alias="codigoATM")
    codigo_adquirente: str | None = None
    tipo_terminal: TipoTerminal
    id_canal: int
    id_agencia: str | None = None
    ubicacion: str | None = None
    numero_serie_atm: str | None = Field(default=None, alias="numeroSerieATM")
    estado: EstadoTerminal
    fecha_instalacion: date | None = None
    fecha_ultimo_mantenimiento: date | None = None


class PageATMTerminal(CamelModel):
    items: list[ATMTerminal]
    page: int
    page_size: int
    total: int


class ATMTerminalCreate(_Entrada):
    codigo_atm: str = Field(alias="codigoATM", pattern=r"^[A-Za-z0-9]{8}$")
    codigo_adquirente: str = Field(pattern=r"^[0-9]{11}$|^[A-Za-z0-9]{5}$")
    tipo_terminal: TipoTerminal
    id_canal: int = Field(gt=0, le=INT32_MAX)
    id_agencia: str | None = Field(default=None, pattern=r"^\d{3}$")
    ubicacion: Texto200 | None = None
    numero_serie_atm: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None
    ) = Field(default=None, alias="numeroSerieATM")
    fecha_instalacion: date


class ATMTerminalUpdate(_Entrada):
    """Datos descriptivos. El código, el canal y el estado no se editan aquí."""

    ubicacion: Texto200 | None = None
    numero_serie_atm: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None
    ) = Field(default=None, alias="numeroSerieATM")
    codigo_adquirente: str | None = Field(
        default=None, pattern=r"^[0-9]{11}$|^[A-Za-z0-9]{5}$"
    )


class ATMTerminalEstadoUpdate(_Entrada):
    estado: EstadoTerminal
    motivo: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
        ]
        | None
    ) = None


class Gaveta(CamelModel):
    id_gaveta: int
    numero_gaveta: int
    id_denominacion: int
    valor: Annotated[float, Field(ge=0)] | None = None
    capacidad: int
    cantidad_actual: int
    monto: Annotated[float, Field(ge=0)] | None = None
    estado: Literal["A", "I"]
    minimo_piezas: int | None = None
    efectivo_bajo: bool = False


class HistorialEstado(CamelModel):
    fecha_hora_utc: datetime | None = None
    usuario_id: int | None = None
    nombre_usuario: str | None = None
    anterior: EstadoTerminal | None = None
    nuevo: EstadoTerminal
    motivo: str | None = None


class GavetaConfig(_Entrada):
    """Alta o cambio de una gaveta (ATM-11: las gavetas se configuran aparte)."""

    id_denominacion: int = Field(gt=0, le=INT32_MAX)
    capacidad: int = Field(strict=True, gt=0, le=100000)
    estado: Literal["A", "I"] = "A"
