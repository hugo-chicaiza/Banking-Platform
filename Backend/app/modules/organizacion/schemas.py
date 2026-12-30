"""Contratos de Organización · Agencias (ORG-01 POST, ORG-02 PATCH).

Columnas reales de Organizacion.Agencia (anexo B, consulta 1):
IdAgencia char(3) PK, Codigo varchar(20) único, TipoAgencia varchar(10)
(CK Matriz/Sucursal), Estado char(1) (CK A/I/C/E, default 'A'), Telefono varchar(15) NULL,
Direccion varchar(250) NULL, FechaCreacion datetime2 (default SQL), IdCiudad int (FK
Catalogo.Ciudad).
"""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.core.api.validaciones import (
    CORREO_OPCIONAL,
    RAZON_SOCIAL,
    RAZON_SOCIAL_OPCIONAL,
    REPRESENTANTE,
)
from app.core.security.cuentas import NumeroProtegido
from app.modules.boveda.schemas import IdInt, TipoBoveda
from app.modules.clientes.service import validar_cedula_ecuatoriana, validar_ruc

ZONA_ECUADOR = ZoneInfo("America/Guayaquil")
INT32_MAX = 2_147_483_647

TipoAgencia = Literal["Matriz", "Sucursal", "Agencia", "Ventanilla", "Movil", "CNB"]
# 'C' existe en CK_Agencia_Estado, pero su significado no está confirmado: la API no
# permite llegar a él ni salir de él (ver service._TRANSICIONES).
EstadoAgencia = Literal["A", "I", "C", "E"]
EstadoSolicitado = Literal["A", "I"]

# Mismo juego de caracteres que los ejemplos reales (001, MTZ-UIO). No se infiere un
# algoritmo de numeración: el cliente envía el IdAgencia y la BD garantiza la unicidad.
IdAgencia = Annotated[str, StringConstraints(pattern=r"^[0-9A-Z]{3}$")]
Codigo = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[A-Z0-9-]+$"
    ),
]


def validar_telefono_agencia(valor: str) -> str:
    if sum(c in "0123456789" for c in valor) < 6:
        raise ValueError("El telefono debe contener al menos seis digitos.")
    return valor


Telefono = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=6, max_length=15, pattern=r"^[+]?[0-9() -]+$"
    ),
    AfterValidator(validar_telefono_agencia),
]
# Sin caracteres de control: termina en reportes y en la auditoría
Direccion = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=250,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
IdCiudad = Annotated[int, Field(ge=1, le=INT32_MAX)]
Motivo = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=300,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]

CodigoSeps = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[A-Z0-9-]+$"
    ),
]


def _texto(maximo: int) -> StringConstraints:
    return StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=maximo,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    )


Responsable = Annotated[str, _texto(150)]
# Referencia de una resolución, permiso o autorización
Referencia = Annotated[str, _texto(100)]


def a_ecuador(valor: datetime) -> datetime:
    """FechaCreacion se guarda en hora de Ecuador sin desfase (default de la tabla)."""
    if valor.tzinfo is None:
        return valor.replace(tzinfo=ZONA_ECUADOR)
    return valor.astimezone(ZONA_ECUADOR)


class _Entrada(CamelModel):
    """Campos desconocidos (IdAgencia en el PATCH, FechaCreacion, Estado en el POST) son 400."""

    model_config = ConfigDict(extra="forbid", validate_by_name=False)


class _DatosOficina(_Entrada):
    codigo_seps: CodigoSeps | None = None
    responsable: Responsable | None = None
    resolucion_apertura: Referencia | None = None
    fecha_informe_asamblea_apertura: date | None = None
    permiso_funcionamiento: Referencia | None = None


class AgenciaCreate(_DatosOficina):
    codigo: Codigo
    tipo_agencia: TipoAgencia
    id_ciudad: IdCiudad
    telefono: Telefono | None = None
    direccion: Direccion | None = None


class _AvisoSuspension(_Entrada):
    """Constancia del aviso a la Superintendencia y al público (COMF arts. 200 y 201):
    solo acompaña a la suspensión (estado I)."""

    fecha_aviso_cierre: date | None = None
    cierre_dispuesto_por_control: bool = False


_AVISO = frozenset(_AvisoSuspension.model_fields)


class AgenciaUpdate(_AvisoSuspension, _DatosOficina):
    """PATCH parcial: solo se cambian los campos presentes. null borra un opcional."""

    codigo: Codigo | None = None
    tipo_agencia: TipoAgencia | None = None
    estado: EstadoSolicitado | None = None
    id_ciudad: IdCiudad | None = None
    telefono: Telefono | None = None
    direccion: Direccion | None = None
    # El informe a la Asamblea se registra también con la oficina ya cerrada
    fecha_informe_asamblea_cierre: date | None = None
    # Obligatorio cuando cambia el estado: queda en la auditoría
    motivo: Motivo | None = None

    @model_validator(mode="after")
    def _validar(self) -> "AgenciaUpdate":
        if self.model_fields_set & _AVISO and self.estado != "I":
            raise ValueError("El aviso solo acompaña a la suspensión.")
        campos = self.model_fields_set - {"motivo"} - _AVISO
        if not campos:
            raise ValueError("Envíe al menos un campo para actualizar.")
        for obligatorio in ("codigo", "tipo_agencia", "estado", "id_ciudad"):
            if obligatorio in campos and getattr(self, obligatorio) is None:
                raise ValueError(f"{obligatorio} no admite null.")
        if "estado" in campos and self.motivo is None:
            raise ValueError("motivo es obligatorio para cambiar el estado.")
        return self


class Agencia(CamelModel):
    id_agencia: str
    codigo: str
    tipo_agencia: TipoAgencia
    estado: EstadoAgencia
    id_ciudad: int
    telefono: str | None = None
    direccion: str | None = None
    fecha_creacion: Annotated[datetime, AfterValidator(a_ecuador)]
    codigo_seps: str | None = None
    responsable: str | None = None
    resolucion_apertura: str | None = None
    fecha_informe_asamblea_apertura: date | None = None
    permiso_funcionamiento: str | None = None
    fecha_cierre: date | None = None
    resolucion_cierre: str | None = None
    fecha_aviso_cierre: date | None = None
    cierre_dispuesto_por_control: bool | None = None
    fecha_informe_asamblea_cierre: date | None = None


class PropuestaBajaAgencia(_AvisoSuspension):
    motivo: Motivo | None = None


class PropuestaEliminacionAgencia(_Entrada):
    estado: Literal["E"]
    motivo: Motivo
    confirmacion: Literal["ELIMINAR"]


class RestauracionAgencia(_Entrada):
    motivo: Motivo


class CierreAgencia(_Entrada):
    fecha_cierre: date
    resolucion_cierre: Referencia
    motivo: Motivo
    # Aviso a la Superintendencia y al público (COMF art. 201)
    fecha_aviso_cierre: date | None = None
    cierre_dispuesto_por_control: bool = False
    fecha_informe_asamblea_cierre: date | None = None


class PropuestaCierreAgencia(CierreAgencia):
    estado: Literal["C"]

    @model_validator(mode="after")
    def _aviso(self) -> Self:
        if self.cierre_dispuesto_por_control:
            return self
        if (
            self.fecha_aviso_cierre is None
            or (self.fecha_cierre - self.fecha_aviso_cierre).days < 5
        ):
            raise ValueError(
                "El aviso de cierre exige al menos 5 días de anticipación."
            )
        return self


class CuentaAsignada(CamelModel):
    id_cuenta: int
    numero_cuenta: NumeroProtegido
    estado: str


class DiferenciaSaldo(CamelModel):
    codigo_cuenta: str
    # Neto deudor del mayor que no corresponde a cuentas ni créditos de la oficina
    importe: Money


class SituacionCierre(CamelModel):
    id_agencia: str
    total_cuentas: int
    # Las primeras 200; total_cuentas cuenta todas
    cuentas: list[CuentaAsignada]
    total_creditos: int
    diferencias_saldo: list[DiferenciaSaldo]
    bloqueos: list[str]


class ReasignacionCuentas(_Entrada):
    id_agencia_destino: IdAgencia
    motivo: Motivo


class PropuestaReasignacion(ReasignacionCuentas):
    estado: Literal["R"]
    actor: int
    total_cuentas: int | None = None
    total_creditos: int | None = None


class PropuestaTipoOficina(_Entrada):
    estado: Literal["T"]
    tipo_agencia: TipoAgencia
    motivo: Motivo


class ActividadOficina(_Entrada):
    codigo_transaccion: Annotated[str, _texto(30)]
    # Sin producto, la fila vale para todos
    id_producto: Annotated[int, Field(ge=1, le=INT32_MAX)] | None = None
    permitida: bool


class MatrizOficina(_Entrada):
    """Sustituye la matriz del tipo: lo que no figure queda sin permiso."""

    actividades: Annotated[list[ActividadOficina], Field(min_length=1, max_length=500)]
    motivo: Motivo

    @model_validator(mode="after")
    def _sin_repetidas(self) -> Self:
        claves = [(a.codigo_transaccion, a.id_producto) for a in self.actividades]
        if len(set(claves)) != len(claves):
            raise ValueError("Hay actividades repetidas.")
        return self


class PropuestaMatriz(MatrizOficina):
    actor: int


class AutorizacionOperacion(_Entrada):
    """Lo que el organismo de control autorizó (o suspendió) a un segmento."""

    segmento: Annotated[int, Field(ge=1, le=5)]
    codigo_transaccion: Annotated[str, _texto(30)]
    permitida: bool
    vigente_desde: date
    motivo: Motivo


class PropuestaAutorizacion(AutorizacionOperacion):
    actor: int


class AutorizacionRegistrada(CamelModel):
    segmento: int
    codigo_transaccion: str
    permitida: bool
    vigente_desde: date
    motivo: str


class ActividadConfigurada(CamelModel):
    tipo_agencia: TipoAgencia
    codigo_transaccion: str
    id_producto: int | None
    permitida: bool


class SegmentoRegistro(_Entrada):
    anio: Annotated[int, Field(ge=2020, le=2100)]
    # 31 de diciembre anterior o, si falta, los últimos estados disponibles
    fecha_corte: date
    activos_corte: Annotated[
        Money, Field(ge=Decimal(0), max_digits=18, decimal_places=2), ValidarDecimal
    ]

    @model_validator(mode="after")
    def _corte(self) -> Self:
        if self.fecha_corte > date(self.anio - 1, 12, 31):
            raise ValueError("El corte no puede pasar del 31 de diciembre anterior.")
        return self


class SegmentoVigencia(CamelModel):
    anio: int
    fecha_corte: date
    activos_corte: Money
    segmento: int
    vigente_desde: date
    vigente_hasta: date | None


LimiteBoveda = Annotated[
    Money, Field(ge=Decimal(0), max_digits=18, decimal_places=2), ValidarDecimal
]


class BovedaAgenciaCreate(_Entrada):
    codigo_boveda: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=10, pattern=r"^[A-Z0-9_-]+$"
        ),
    ]
    tipo_boveda: TipoBoveda
    id_boveda_superior: IdInt | None = None
    limite_minimo: LimiteBoveda
    limite_maximo: LimiteBoveda

    @model_validator(mode="after")
    def _validar(self) -> Self:
        if (self.tipo_boveda == "General") != (self.id_boveda_superior is None):
            raise ValueError("Solo la bóveda General se configura sin bóveda superior.")
        if self.limite_minimo >= self.limite_maximo:
            raise ValueError("El límite mínimo debe ser menor al máximo.")
        return self


class BovedaEstadoUpdate(_Entrada):
    estado: Literal["I", "E"]


class BovedaAgencia(CamelModel):
    id_boveda: int
    codigo_boveda: str
    tipo_boveda: TipoBoveda
    id_agencia: str
    id_boveda_superior: int | None
    limite_minimo: Money
    limite_maximo: Money
    estado: Literal["A", "I", "E"]


class ConfiguracionBovedasAgencia(CamelModel):
    bovedas: list[BovedaAgencia]
    superiores_mayor: list[BovedaAgencia]
    bloqueos_activacion: list[str]


# Contratos heredados: endpoint PATCH /agencias/{id_agencia}/estado.
class AgenciaEstadoUpdate(_AvisoSuspension):
    estado: Literal["A", "I", "C"]
    motivo: Motivo | None = None

    @model_validator(mode="after")
    def _solo_suspension(self) -> Self:
        if self.model_fields_set & _AVISO and self.estado != "I":
            raise ValueError("El aviso solo acompaña a la suspensión.")
        return self


class AgenciaEstado(CamelModel):
    id_agencia: str
    estado: EstadoAgencia


class PresentacionInstitucion(CamelModel):
    """Datos públicos mínimos; no incluye información legal ni de auditoría."""

    nombre: str | None
    sitio_web: str | None
    # Gestión de logos fuera del alcance actual; reservado en el contrato.
    logo_url: None = None
    origen: Literal["ENTIDAD", "ENTORNO", "SIN_CONFIGURAR"]


EstadoEntidad = Literal["A", "I"]


def _ruc_valido(ruc: str) -> str:
    valido, motivo = validar_ruc(ruc)
    if not valido:
        raise ValueError(motivo)
    return ruc


def _identificacion_representante(valor: str) -> str:
    """El representante es una persona: cédula, o su RUC (cédula + 001)."""
    if len(valor) == 13:
        valido, motivo = validar_ruc(valor)
        if valido and int(valor[2]) >= 6:
            valido, motivo = (
                False,
                "El RUC del representante debe ser de persona natural.",
            )
    else:
        valido, motivo = validar_cedula_ecuatoriana(valor)
    if not valido:
        raise ValueError(motivo)
    return valor


RucEntidad = Annotated[
    str,
    StringConstraints(min_length=13, max_length=13, pattern=r"^[0-9]{10}001$"),
    AfterValidator(_ruc_valido),
]
TextoEntidad = Annotated[
    str, StringConstraints(min_length=1, max_length=250, pattern=r"\S")
]
TipoOrganizacionEntidad = Annotated[
    str, StringConstraints(min_length=1, max_length=60, pattern=r"\S")
]
IdentificacionRepresentanteEntidad = Annotated[
    str,
    StringConstraints(min_length=10, max_length=13, pattern=r"^[0-9]{10}(001)?$"),
    AfterValidator(_identificacion_representante),
]
SegmentoEntidad = Annotated[int, Field(strict=True, ge=1, le=5)]
TipoCooperativa = Literal["Abierta", "Cerrada"]
CodigoInterno = Annotated[str, _texto(20)]
# Ente de control -> código (SEPS, BCE, SRI, UAFE, COSEDE...)
Pares = Annotated[
    dict[Annotated[str, _texto(40)], Annotated[str, _texto(100)]],
    Field(max_length=15),
]


class Entidad(CamelModel):
    """Datos persistidos de la única entidad, incluidos los campos de auditoría."""

    id_entidad: int
    ruc: str
    razon_social: str
    nombre_comercial: str | None
    tipo_organizacion: str
    segmento: int | None
    numero_resolucion_seps: str | None
    fecha_constitucion: date
    representante_legal: str
    identificacion_representante: str
    telefono: str | None
    email: str | None
    sitio_web: str | None
    estado: EstadoEntidad
    fecha_registro: datetime
    modificado_por: int
    codigo_interno: str | None = None
    direccion: str | None = None
    codigos_control: dict[str, str] | None = None
    datos_adicionales: dict[str, str] | None = None
    tipo_cooperativa: TipoCooperativa | None = None
    referencia_autorizacion_terceros: str | None = None

    @field_validator("codigos_control", "datos_adicionales", mode="before")
    @classmethod
    def _desde_json(cls, valor: object) -> object:
        return json.loads(valor) if isinstance(valor, str) else valor


class EntidadCreate(CamelModel):
    """Datos del alta inicial. Identificador, fecha y autor se asignan en el backend."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "ruc": "1790000000001",
                    "razonSocial": "Cooperativa de prueba",
                    "fechaConstitucion": "2000-01-01",
                    "representanteLegal": "Representante de prueba",
                    "identificacionRepresentante": "1710034065",
                }
            ]
        },
    )

    ruc: RucEntidad
    razon_social: Annotated[TextoEntidad, RAZON_SOCIAL]
    nombre_comercial: Annotated[str, RAZON_SOCIAL_OPCIONAL] | None = Field(
        default=None, max_length=150
    )
    tipo_organizacion: TipoOrganizacionEntidad = "Cooperativa de Ahorro y Credito"
    segmento: SegmentoEntidad | None = None
    numero_resolucion_seps: str | None = Field(default=None, max_length=60)
    fecha_constitucion: date
    representante_legal: Annotated[TextoEntidad, REPRESENTANTE]
    identificacion_representante: IdentificacionRepresentanteEntidad
    telefono: str | None = Field(default=None, max_length=15)
    email: Annotated[str, CORREO_OPCIONAL] | None = Field(default=None, max_length=150)
    sitio_web: str | None = Field(default=None, max_length=150)
    estado: EstadoEntidad = "A"
    codigo_interno: CodigoInterno | None = None
    direccion: Direccion | None = None
    codigos_control: Pares | None = None
    datos_adicionales: Pares | None = None
    tipo_cooperativa: TipoCooperativa | None = None
    referencia_autorizacion_terceros: Referencia | None = None


class TercerosSolicitud(_Entrada):
    """Con quién opera la cooperativa: se cambia con la aprobación de otra persona."""

    tipo_cooperativa: TipoCooperativa | None
    referencia_autorizacion_terceros: Referencia | None
    motivo: Motivo


class PropuestaTerceros(TercerosSolicitud):
    actor: int


class EntidadUpdate(CamelModel):
    """Omitir conserva el valor. null vacía exclusivamente columnas anulables."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "minProperties": 1,
            "examples": [
                {"nombreComercial": "Cooperativa Ejemplo", "telefono": "022345678"}
            ],
        },
    )

    ruc: RucEntidad | SkipJsonSchema[None] = None
    razon_social: TextoEntidad | SkipJsonSchema[None] = None
    nombre_comercial: str | None = Field(default=None, max_length=150)
    tipo_organizacion: TipoOrganizacionEntidad | SkipJsonSchema[None] = None
    segmento: SegmentoEntidad | None = None
    numero_resolucion_seps: str | None = Field(default=None, max_length=60)
    fecha_constitucion: date | SkipJsonSchema[None] = None
    representante_legal: TextoEntidad | SkipJsonSchema[None] = None
    identificacion_representante: (
        IdentificacionRepresentanteEntidad | SkipJsonSchema[None]
    ) = None
    telefono: str | None = Field(default=None, max_length=15)
    email: str | None = Field(default=None, max_length=150)
    sitio_web: str | None = Field(default=None, max_length=150)
    estado: EstadoEntidad | SkipJsonSchema[None] = None
    codigo_interno: CodigoInterno | None = None
    direccion: Direccion | None = None
    codigos_control: Pares | None = None
    datos_adicionales: Pares | None = None
    tipo_cooperativa: TipoCooperativa | None = None
    referencia_autorizacion_terceros: Referencia | None = None

    @field_validator(
        "ruc",
        "razon_social",
        "tipo_organizacion",
        "fecha_constitucion",
        "representante_legal",
        "identificacion_representante",
        "estado",
        mode="before",
    )
    @classmethod
    def no_anulable(cls, valor: object) -> object:
        if valor is None:
            raise ValueError("El campo no admite null.")
        return valor

    @model_validator(mode="after")
    def exigir_campos(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Envíe al menos un campo para actualizar.")
        return self
