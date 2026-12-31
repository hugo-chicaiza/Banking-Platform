"""Contratos de los archivos por lotes (PAR-I08.2)."""

from datetime import datetime, time
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from app.core.api.schemas import CamelModel

Tipo = Literal["TEXTO", "ENTERO", "DECIMAL", "FECHA", "BOOLEANO"]
NombreColumna = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,47}$")
]


class Columna(CamelModel):
    model_config = ConfigDict(extra="forbid")
    nombre: NombreColumna
    tipo: Tipo = "TEXTO"
    obligatoria: bool = True


class DefinicionEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]{1,48}$")]
    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    proceso: Literal["CUENTAS"]
    sentido: Literal["IMPORTAR", "EXPORTAR"] = "IMPORTAR"
    formato: Literal["EXCEL", "XML", "JSON"]
    columnas: list[Columna] = Field(min_length=1, max_length=50)
    totales_control: list[NombreColumna] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def coherente(self) -> "DefinicionEntrada":
        tipos = {c.nombre: c.tipo for c in self.columnas}
        if len(tipos) != len(self.columnas):
            raise ValueError("Hay columnas repetidas.")
        if any(tipos.get(c) not in ("ENTERO", "DECIMAL") for c in self.totales_control):
            raise ValueError("Los totales de control son de columnas numéricas.")
        return self


class Definicion(DefinicionEntrada):
    model_config = ConfigDict(extra="ignore")
    id_definicion: int


class ProgramacionEntrada(CamelModel):
    """Cada N minutos o a una hora diaria de Ecuador, no ambos."""

    model_config = ConfigDict(extra="forbid")
    id_definicion: int = Field(ge=1, le=2147483647)
    cada_minutos: int | None = Field(default=None, ge=1, le=43200)
    hora_diaria: time | None = None

    @model_validator(mode="after")
    def una_cadencia(self) -> "ProgramacionEntrada":
        if (self.cada_minutos is None) == (self.hora_diaria is None):
            raise ValueError("Indique cadaMinutos u horaDiaria.")
        return self


class Programacion(ProgramacionEntrada):
    model_config = ConfigDict(extra="ignore")
    id_programacion: int
    activa: bool
    ultima_ejecucion_utc: datetime | None


class Lote(CamelModel):
    id_lote: int
    id_definicion: int
    nombre_archivo: str
    estado: str
    total_filas: int
    aplicadas: int
    rechazadas: int
    creado_en_utc: datetime


class Fila(CamelModel):
    numero_fila: int
    estado: str
    motivo: str | None
    referencia: str | None
    datos: dict[str, Any]


class LoteDetalle(Lote):
    filas: list[Fila]


class Correccion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    numero_fila: int = Field(ge=1)
    datos: dict[str, Any]


class Reproceso(CamelModel):
    """Sin `filas`, reintenta las rechazadas tal como están."""

    model_config = ConfigDict(extra="forbid")
    filas: list[Correccion] = Field(default_factory=list, max_length=1000)
