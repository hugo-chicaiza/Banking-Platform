from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from pydantic_core import PydanticCustomError

from app.core.api.schemas import CamelModel, Money
from app.core.api.validaciones import (
    CORREO,
    DE_NOMBRE,
    DE_RAZON_SOCIAL,
    NOMBRE,
    RAZON_SOCIAL,
)
from app.core.security.cuentas import NumeroProtegido
from app.modules.clientes.parecidos import MINIMO_DIGITOS, numero_nacional
from app.modules.cuentas.schemas import EstadoCuenta, MonedaUsd
from app.modules.tarjetas.schemas import Tarjeta

TipoDocumento = Literal["C", "R", "P"]
TipoCliente = Literal["Natural", "Juridico"]
Genero = Literal["M", "F"]
EstadoCivil = Literal["Soltero", "Casado", "Divorciado", "Viudo", "Union Libre"]
TipoDireccion = Annotated[
    str, Field(min_length=1, max_length=20, pattern=r"^[^\x00-\x1f\x7f]+$")
]
EstadoCliente = Literal[
    "Pendiente", "Activo", "Bloqueado", "Inactivo", "Cerrado", "Eliminado", "Suspendido"
]
EstadoDireccion = Literal["Activo", "Inactivo", "Eliminado"]

TextoCliente = Annotated[
    str, StringConstraints(min_length=1, max_length=250, pattern=r"\S")
]
EmailCliente = Annotated[
    str, Field(min_length=5, max_length=150, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
]
EmailPrincipal = Annotated[
    EmailCliente,
    BeforeValidator(
        lambda valor: valor.strip().lower() if isinstance(valor, str) else valor
    ),
]
# Lo que se ingresa ahora; lo guardado y la búsqueda usan los tipos de arriba
NombrePersona = Annotated[TextoCliente, NOMBRE]
RazonSocial = Annotated[TextoCliente, RAZON_SOCIAL]
EmailNuevo = Annotated[EmailPrincipal, CORREO]
CodigoPostal = Annotated[str, Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]

# ---------------------------------------------------------------------------
# CLI-01 · Validación de identificación
# ---------------------------------------------------------------------------


class ValidacionDocumentoBody(CamelModel):
    """Body de POST /api/v1/clientes/validaciones/documento (CLI-01)."""

    model_config = ConfigDict(extra="forbid")

    tipo_documento: TipoDocumento
    identificacion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=13)
    ]


class ValidacionIdentificacion(CamelModel):
    """Respuesta de POST /api/v1/clientes/validaciones/documento (CLI-01)."""

    valida: bool
    existe: bool
    id_cliente: int | None = None
    mensaje: str
    reincorporable: bool = False
    estado: str | None = None
    advertencias: list[str] = Field(default_factory=list)
    version_reglas: str | None = None
    tipo_coincidencia: Literal["EXACTA", "EQUIVALENCIA"] | None = None
    estado_documento: (
        Literal["VIGENTE", "VENCIDO", "POR_COMPLETAR", "POR_CORREGIR", "ANULADO"] | None
    ) = None


class ConsultaDocumentoBody(CamelModel):
    model_config = ConfigDict(extra="forbid")

    tipo_documento: Annotated[str, Field(pattern=r"^[A-Z0-9]{1,10}$")]
    numero: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
    ]
    codigo_pais_emision: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    # Tipo de la ficha que se registra. Una persona jurídica es un cliente independiente
    # de la persona natural con la misma cédula: su RUC no se toma como equivalente.
    tipo_cliente: Literal["Natural", "Juridico"] | None = None


class TipoDocumentoIdentidad(CamelModel):
    codigo: str
    nombre: str
    algoritmo: Literal["EC_CEDULA", "EC_RUC", "NINGUNO"]
    patron_caracteres: Literal["DIGITOS", "ALFANUMERICO"]
    longitud_minima: int
    longitud_maxima: int
    aplica_natural: bool
    aplica_juridico: bool
    requiere_pais: bool
    requiere_vencimiento: bool
    digito_verificador_bloquea: bool = True
    permite_principal: bool
    accion_al_vencer: Literal["Avisar", "Suspender"]
    activo: bool
    version: str
    admite_vigencia: bool = False
    vigente: bool = True
    vigencia_desde: date | None = None
    vigencia_hasta: date | None = None


MotivoDocumento = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
VersionDocumento = Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{16}$")]


class DocumentoNuevo(ConsultaDocumentoBody):
    fecha_emision: date | None = None
    fecha_vencimiento: date | None = None
    motivo: MotivoDocumento


class DocumentoCambio(CamelModel):
    model_config = ConfigDict(extra="forbid")

    version: VersionDocumento
    motivo: MotivoDocumento
    accion: Literal["RENOVAR", "ANULAR", "MARCAR_ERROR"]
    fecha_emision: date | None = None
    fecha_vencimiento: date | None = None
    codigo_pais_emision: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class DocumentoPrincipal(CamelModel):
    model_config = ConfigDict(extra="forbid")

    version: VersionDocumento
    motivo: MotivoDocumento
    anular_anterior: bool = False


class TipoDocumentoEscritura(CamelModel):
    model_config = ConfigDict(extra="forbid")

    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    algoritmo: Literal["EC_CEDULA", "EC_RUC", "NINGUNO"]
    patron_caracteres: Literal["DIGITOS", "ALFANUMERICO"]
    longitud_minima: Annotated[int, Field(ge=1, le=20)]
    longitud_maxima: Annotated[int, Field(ge=1, le=20)]
    aplica_natural: bool
    aplica_juridico: bool
    requiere_pais: bool
    requiere_vencimiento: bool
    digito_verificador_bloquea: bool = True
    permite_principal: bool
    accion_al_vencer: Literal["Avisar", "Suspender"]
    activo: bool
    vigencia_desde: date | None = None
    vigencia_hasta: date | None = None
    motivo: MotivoDocumento
    version: VersionDocumento | None = None


class TipoDocumentoNuevo(TipoDocumentoEscritura):
    codigo: Annotated[str, Field(pattern=r"^[A-Z0-9]{1,10}$")]


# ---------------------------------------------------------------------------
# CLI-02 · Registro de cliente
# ---------------------------------------------------------------------------


class DireccionCreate(CamelModel):
    """Dirección principal enviada en el alta de cliente (CLI-02)."""

    model_config = ConfigDict(extra="forbid")

    tipo_direccion: TipoDireccion = "Domicilio"
    codigo_pais: str = Field(default="ECU", min_length=3, max_length=3)
    id_ciudad: int
    sector: str | None = Field(default=None, max_length=50)
    calle_direccion: TextoCliente
    referencia_ubicacion: TextoCliente
    codigo_postal: CodigoPostal | None = None
    es_principal: Literal[True] = True


class Direccion(CamelModel):
    """Representación de una dirección devuelta por el API."""

    id_direccion: int
    tipo_direccion: TipoDireccion
    codigo_pais: str
    id_ciudad: int
    sector: str | None = None
    calle_direccion: str
    referencia_ubicacion: str
    codigo_postal: str | None = None
    es_principal: bool
    estado: str = "Activo"


class DatosAltaCliente(CamelModel):
    """Body de POST /api/v1/clientes (CLI-02)."""

    model_config = ConfigDict(extra="forbid")

    identificacion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
    ]
    tipo_documento: Annotated[str, Field(pattern=r"^[A-Z0-9]{1,10}$")]
    codigo_pais_emision: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    fecha_emision: date | None = None
    fecha_vencimiento: date | None = None
    tipo_cliente: TipoCliente
    nombres: TextoCliente | None
    apellidos: TextoCliente | None = None
    razon_social: TextoCliente | None = None
    nombre_comercial: TextoCliente | None = None
    id_actividad_economica: int | None = None
    fecha_nacimiento: date | None
    genero: Genero | None = None
    estado_civil: EstadoCivil | None = None
    codigo_pais_nacionalidad: str = Field(default="ECU", min_length=3, max_length=3)
    telefono_convencional: str | None = Field(default=None, max_length=15)
    telefono_celular: str = Field(min_length=7, max_length=15)
    consentimiento_datos: bool
    direccion: DireccionCreate


class ClienteCreate(DatosAltaCliente):
    # El esquema de alta histórica exige ambos campos del esquema común.
    nombres: TextoCliente  # pyright: ignore[reportIncompatibleVariableOverride]
    fecha_nacimiento: date  # pyright: ignore[reportIncompatibleVariableOverride]
    email: EmailPrincipal


class Cliente(CamelModel):
    """Representación de un cliente devuelto por el API (CLI-02, CLI-04)."""

    id_cliente: int
    identificacion: str
    tipo_documento: str
    tipo_cliente: TipoCliente
    nombres: str
    apellidos: str | None = None
    razon_social: str | None = None
    nombre_comercial: str | None = None
    id_actividad_economica: int | None = None
    # E5-05: en las respuestas llega null; solo se muestra el año en el campo enmascarado.
    fecha_nacimiento: date | None
    fecha_nacimiento_enmascarada: str | None = None
    fecha_constitucion: date | None = None
    genero: Genero | None = None
    estado_civil: EstadoCivil | None = None
    codigo_pais_nacionalidad: str
    telefono_convencional: str | None = None
    telefono_celular: str
    email: str | None
    consentimiento_datos: bool
    fecha_consentimiento: datetime
    estado: str
    motivo_estado: str | None = None
    fecha_registro: datetime
    creado_por: int
    direcciones: list[Direccion]
    # E5-04: marca manual "verificado por el personal" del correo principal.
    email_verificado: bool = False
    fecha_email_verificado: datetime | None = None
    # E5-05: agencia donde se registró (NULL en clientes anteriores sin dato).
    id_agencia_registro: str | None = None


class ClienteDetalle(Cliente):
    """La ficha de un cliente y las que se unieron con ella (CLI-04, CLI-I02)."""

    # La ficha que quedó en lugar de esta, si se unió a otra
    id_cliente_principal: int | None
    # Las fichas cerradas que quedaron en esta
    fichas_unidas: list[int]


Identificacion = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=13)
]
IdEntero = Annotated[int, Field(gt=0, le=2147483647)]

# E5-04: los ordinarios se aplican al instante; los sensibles los aprueba otra persona.
CAMPOS_ORDINARIOS = frozenset(
    {
        "nombre_comercial",
        "id_actividad_economica",
        "estado_civil",
        "telefono_convencional",
        "telefono_celular",
    }
)
CAMPOS_SENSIBLES = frozenset(
    {
        "nombres",
        "apellidos",
        "razon_social",
        "fecha_nacimiento",
        "tipo_documento",
        "identificacion",
        "email",
    }
)
# Un cambio de nombre o documento exige respaldo cuando CLI_EXIGE_ARCHIVOS está activo.
CAMPOS_CON_RESPALDO = frozenset(
    {"nombres", "apellidos", "razon_social", "tipo_documento", "identificacion"}
)
_NO_ANULABLES = (
    "nombres",
    "telefono_celular",
    "email",
    "fecha_nacimiento",
    "tipo_documento",
    "identificacion",
)


def _no_nulo(valor: Any) -> Any:
    if valor is None:
        raise ValueError("El campo no admite null.")
    return valor


def _texto_no_vacio(valor: str | None) -> str | None:
    if valor is not None and not valor.strip():
        raise ValueError("El campo no puede contener solo espacios.")
    return valor


class ClienteUpdate(CamelModel):
    """CLI-05: omitir conserva el valor; null solo borra campos anulables."""

    model_config = ConfigDict(extra="forbid")

    nombres: TextoCliente | SkipJsonSchema[None] = None
    apellidos: TextoCliente | None = None
    razon_social: TextoCliente | None = None
    nombre_comercial: TextoCliente | None = None
    id_actividad_economica: int | None = None
    estado_civil: EstadoCivil | None = None
    telefono_convencional: str | None = Field(default=None, max_length=15)
    telefono_celular: str | SkipJsonSchema[None] = Field(
        default=None, min_length=7, max_length=15
    )
    email: EmailPrincipal | SkipJsonSchema[None] = None
    fecha_nacimiento: date | SkipJsonSchema[None] = None
    tipo_documento: TipoDocumento | SkipJsonSchema[None] = None
    identificacion: Identificacion | SkipJsonSchema[None] = None
    # Archivo de E5-08 que respalda un cambio de nombre o documento.
    id_archivo_respaldo: IdEntero | None = None

    @field_validator(*_NO_ANULABLES, mode="before")
    @classmethod
    def no_anulable(cls, valor: Any) -> Any:
        return _no_nulo(valor)

    @field_validator("nombres", "apellidos", "razon_social", "nombre_comercial")
    @classmethod
    def texto_no_vacio(cls, valor: str | None) -> str | None:
        return _texto_no_vacio(valor)


class CambiosSensibles(CamelModel):
    """Campos sensibles congelados en la solicitud de E0-08 (E5-04)."""

    model_config = ConfigDict(extra="forbid")

    nombres: TextoCliente | None = None
    apellidos: TextoCliente | None = None
    razon_social: TextoCliente | None = None
    fecha_nacimiento: date | None = None
    tipo_documento: TipoDocumento | None = None
    identificacion: Identificacion | None = None
    email: EmailPrincipal | None = None

    @field_validator(
        *(c for c in _NO_ANULABLES if c != "telefono_celular"), mode="before"
    )
    @classmethod
    def no_anulable(cls, valor: Any) -> Any:
        return _no_nulo(valor)

    @field_validator("nombres", "apellidos", "razon_social")
    @classmethod
    def texto_no_vacio(cls, valor: str | None) -> str | None:
        return _texto_no_vacio(valor)


class ContenidoEdicion(CamelModel):
    """Contenido de CLI-EDITAR; el autor y su IP se fijan en el servidor."""

    model_config = ConfigDict(extra="forbid")

    cambios: CambiosSensibles
    id_archivo_respaldo: IdEntero | None = None
    modificado_por: IdEntero
    direccion_ip: str = Field(min_length=1, max_length=45)

    @field_validator("cambios")
    @classmethod
    def con_cambios(cls, valor: CambiosSensibles) -> CambiosSensibles:
        if not valor.model_fields_set:
            raise ValueError("La solicitud no contiene cambios.")
        return valor


class ClienteEstadoUpdate(CamelModel):
    """Contrato CLI-06; MotivoEstado es VARCHAR(300) en SQL Server."""

    model_config = ConfigDict(extra="forbid")

    estado: Literal["Activo", "Inactivo", "Suspendido", "Bloqueado", "Eliminado"]
    motivo: str = Field(min_length=1, max_length=300)

    @field_validator("motivo")
    @classmethod
    def motivo_no_vacio(cls, valor: str) -> str:
        if not valor.strip():
            raise ValueError("El motivo no puede contener solo espacios.")
        return valor


# ---------------------------------------------------------------------------
# Administración de direcciones del cliente
# ---------------------------------------------------------------------------


class DireccionNueva(CamelModel):
    """Body de POST /api/v1/clientes/{idCliente}/direcciones (CLI-10)."""

    model_config = ConfigDict(extra="forbid")

    tipo_direccion: TipoDireccion = "Domicilio"
    codigo_pais: str = Field(default="ECU", min_length=3, max_length=3)
    id_ciudad: int
    sector: str | None = Field(default=None, max_length=50)
    calle_direccion: TextoCliente
    referencia_ubicacion: TextoCliente
    codigo_postal: CodigoPostal | None = None
    es_principal: bool = False


class DireccionUpdate(CamelModel):
    """Body de PATCH /api/v1/clientes/{idCliente}/direcciones/{idDireccion} (CLI-11).

    Todos los campos son opcionales para soportar patch parcial.
    """

    model_config = ConfigDict(extra="forbid")

    tipo_direccion: TipoDireccion | SkipJsonSchema[None] = None
    codigo_pais: str | SkipJsonSchema[None] = Field(
        default=None, min_length=3, max_length=3
    )
    id_ciudad: int | SkipJsonSchema[None] = None
    sector: str | None = Field(default=None, max_length=50)
    calle_direccion: TextoCliente | SkipJsonSchema[None] = None
    referencia_ubicacion: TextoCliente | SkipJsonSchema[None] = None
    codigo_postal: CodigoPostal | None = None
    es_principal: bool | SkipJsonSchema[None] = None

    @field_validator(
        "tipo_direccion",
        "codigo_pais",
        "id_ciudad",
        "calle_direccion",
        "referencia_ubicacion",
        "es_principal",
        mode="before",
    )
    @classmethod
    def no_anulable(cls, valor: Any) -> Any:
        if valor is None:
            raise ValueError("El campo no admite null.")
        return valor


# CLI-13 / CLI-14 · Evaluaciones de riesgo
NivelRiesgoLAFT = Literal["Bajo", "Medio", "Alto"]
ResultadoEvaluacion = Literal["Aprobado", "Observado", "Rechazado"]


MAX_ANTECEDENTES_EVALUACION = 30


class RiesgoCreate(CamelModel):
    """E5-06 · Lo que declara el personal (CLI-13): si es PEP y TODOS los antecedentes
    encontrados. El nivel LAFT y el resultado los calcula el backend: el formulario no
    puede elegirlos, así no se prueban combinaciones hasta "pasar" la evaluación."""

    model_config = ConfigDict(extra="forbid")

    es_pep: bool = Field(alias="esPEP")
    antecedentes: list[IdEntero] = Field(
        default_factory=list, max_length=MAX_ANTECEDENTES_EVALUACION
    )
    observaciones: str | None = Field(default=None, max_length=250)

    @field_validator("antecedentes")
    @classmethod
    def sin_repetidos(cls, valor: list[int]) -> list[int]:
        if len(set(valor)) != len(valor):
            raise ValueError("Cada antecedente se marca una sola vez.")
        return valor


class ClienteReincorporacion(ClienteCreate):
    """Body de POST /api/v1/clientes/reincorporaciones (E5-07): los datos del cliente y su
    verificación de antecedentes, que se aprueban juntos en una sola solicitud."""

    riesgo: RiesgoCreate
    # Lo que se ingresa en la petición tiene la forma nueva. La solicitud congelada se relee
    # como `ClienteCreate`, que no la exige.
    apellidos: NombrePersona | None = None
    razon_social: RazonSocial | None = None
    nombre_comercial: RazonSocial | None = None
    email: EmailNuevo  # pyright: ignore[reportIncompatibleVariableOverride]

    @field_validator("nombres")
    @classmethod
    def forma_de_nombres(cls, valor: str, info: ValidationInfo) -> str:
        # En una persona jurídica "nombres" guarda la razón social
        natural = info.data.get("tipo_cliente") == "Natural"
        cumple, mensaje = DE_NOMBRE if natural else DE_RAZON_SOCIAL
        if not cumple(valor):
            raise PydanticCustomError("nombre_invalido", mensaje)
        return valor


class RiesgoDatos(CamelModel):
    """Resultado de una evaluación (calculado por el backend)."""

    nivel_riesgo_laft: NivelRiesgoLAFT = Field(alias="nivelRiesgoLAFT")
    es_pep: bool = Field(default=False, alias="esPEP")
    resultado_evaluacion: ResultadoEvaluacion
    tiene_antecedentes: bool = False
    # El antecedente más grave; la lista completa va en `antecedentes`.
    id_tipo_antecedente: int | None = None
    antecedentes: list[int] = Field(default_factory=list)
    observaciones: str | None = Field(default=None, max_length=250)


class Riesgo(RiesgoDatos):
    """Evaluación persistida, incluida su vigencia (CLI-14)."""

    id_evaluacion: int
    id_cliente: int
    fecha_evaluacion: datetime
    evaluador: int
    es_vigente: bool
    vigente_hasta: date | None = None
    id_solicitud: int | None = None


class ContenidoRiesgo(CamelModel):
    """Contenido congelado en la solicitud de CLI-RIESGO (E5-06)."""

    model_config = ConfigDict(extra="forbid")

    nivel_riesgo_laft: NivelRiesgoLAFT = Field(alias="nivelRiesgoLAFT")
    es_pep: bool = Field(default=False, alias="esPEP")
    resultado_evaluacion: ResultadoEvaluacion = Field(alias="resultadoEvaluacion")
    tiene_antecedentes: bool = False
    id_tipo_antecedente: int | None = None
    # Vacía en las solicitudes anteriores a la evaluación automática.
    antecedentes: list[IdEntero] = Field(
        default_factory=list, max_length=MAX_ANTECEDENTES_EVALUACION
    )
    observaciones: str | None = Field(default=None, max_length=250)
    evaluador: IdEntero
    direccion_ip: str = Field(min_length=1, max_length=45)


class RiesgoRegistrado(Riesgo):
    """Evaluación y estado del cliente después del trigger (CLI-13)."""

    estado_cliente: EstadoCliente


class EvaluacionAlta(CamelModel):
    """Resultado de la verificación de antecedentes enviada con el alta (E5-06).

    `REGISTRADA`: el backend calculó y guardó la evaluación (`resultado`). `EN_REVISION`:
    PEP o delito Alto, espera la aprobación de otra persona (`idSolicitud`).
    `NO_REGISTRADA`: el cliente quedó creado pero la evaluación falló (`codigo`); el turno
    no se consumió y se completa desde la ficha."""

    estado: Literal["REGISTRADA", "EN_REVISION", "NO_REGISTRADA"]
    resultado: str | None = None
    id_solicitud: int | None = None
    codigo: str | None = None


class ClienteRegistrado(Cliente):
    """Alta (CLI-02) con el resultado de la verificación de antecedentes."""

    evaluacion_riesgo: EvaluacionAlta


class EstadoEvaluacionRiesgo(CamelModel):
    """E5-06 · Si el personal puede enviar una evaluación ahora.

    La primera es libre; cada evaluación posterior exige una reevaluación que un
    SUPERVISOR o ADMIN autorizó, y la apertura se consume con una sola evaluación."""

    puede_evaluar: bool
    motivo: Literal[
        "PRIMERA_EVALUACION", "REEVALUACION_AUTORIZADA", "REQUIERE_REEVALUACION"
    ]
    id_apertura: int | None = None


class SolicitudReevaluacionRiesgo(CamelModel):
    """E5-06 · Pedido de reevaluación: el motivo queda auditado en la cola E0-08."""

    model_config = ConfigDict(extra="forbid")

    motivo: str = Field(min_length=10, max_length=300)

    @field_validator("motivo")
    @classmethod
    def motivo_con_texto(cls, valor: str) -> str:
        valor = valor.strip()
        if len(valor) < 10:
            raise ValueError(
                "Explica el motivo de la reevaluación (10 caracteres o más)."
            )
        return valor


CodigoAgencia = Annotated[str, Field(pattern=r"^[0-9]{3}$")]
TextoBusqueda = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=100,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
OrdenCliente = Annotated[str, Field(max_length=40)]


def _telefono_completo(valor: str) -> str:
    if len(numero_nacional(valor)) < MINIMO_DIGITOS:
        raise ValueError("Escribe el teléfono completo, con 7 dígitos o más.")
    return valor


TelefonoBusqueda = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=25, pattern=r"^[0-9+(). -]+$"),
    AfterValidator(_telefono_completo),
]


class ParecidosBody(CamelModel):
    """CLI-I02.2 · Datos de la persona por registrar. Van en el cuerpo, no en la URL."""

    model_config = ConfigDict(extra="forbid")

    nombres: TextoCliente
    apellidos: TextoCliente
    fecha_nacimiento: date | None = None
    telefono_celular: TelefonoBusqueda | None = None
    email: EmailPrincipal | None = None

    @model_validator(mode="after")
    def _con_que_comparar(self) -> "ParecidosBody":
        if not (self.fecha_nacimiento or self.telefono_celular or self.email):
            raise ValueError("Indica la fecha de nacimiento, el celular o el correo.")
        return self


MotivoParecido = Literal["NACIMIENTO", "TELEFONO", "CORREO"]


class FichaParecida(CamelModel):
    """Cliente que podría ser la misma persona, con lo justo para reconocerlo."""

    id_cliente: int
    nombre: str
    identificacion: str
    estado: EstadoCliente
    id_agencia_registro: str | None
    coincidencias: list[MotivoParecido]


class Parecidos(CamelModel):
    fichas: list[FichaParecida]


class FusionBody(CamelModel):
    """CLI-I02.3 · La ficha que queda y por qué se une la otra."""

    model_config = ConfigDict(extra="forbid")

    id_cliente_principal: Annotated[int, Field(gt=0)]
    motivo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
    ]


class CantidadesFicha(CamelModel):
    cuentas: int
    tarjetas: int
    creditos: int
    solicitudes: int
    garantias: int
    documentos: int
    relaciones: int
    autorizaciones: int


class FichaComparada(CamelModel):
    id_cliente: int
    tipo_cliente: TipoCliente
    nombre: str
    tipo_documento: str
    documento: str
    estado: EstadoCliente
    id_agencia_registro: str | None
    fecha_registro: datetime
    cantidades: CantidadesFicha


class ImpedimentoFusion(CamelModel):
    codigo: str
    mensaje: str


class ComparacionFichas(CamelModel):
    """Las dos fichas lado a lado y lo que falta para poder unirlas."""

    repetida: FichaComparada
    principal: FichaComparada
    estado_resultante: EstadoCliente
    reevaluar_riesgo: bool
    impedimentos: list[ImpedimentoFusion]


class ClienteBusqueda(CamelModel):
    """E5-05 · Filtros en el cuerpo: documento, nombre, teléfono y correo nunca van en
    la URL ni en los registros (ASVS 14.2.1)."""

    model_config = ConfigDict(extra="forbid")

    identificacion: Identificacion | None = None
    # Coincide con el inicio de cualquier palabra de nombres, apellidos o razón social;
    # después salen los que suenan parecido (Gonzales y González).
    nombre: TextoBusqueda | None = None
    # Celular o convencional, con o sin +593, espacios o guiones.
    telefono: TelefonoBusqueda | None = None
    email: EmailCliente | None = None
    estado: EstadoCliente | None = None
    id_agencia_registro: CodigoAgencia | None = None
    tipo_cliente: TipoCliente | None = None
    # PAR-I09: número de cliente o de cuenta que tenía en una entidad absorbida.
    numero_anterior: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
        ]
        | None
    ) = None
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=20, ge=1, le=100)
    sort: OrdenCliente | None = None

    @field_validator("email")
    @classmethod
    def email_minusculas(cls, valor: str | None) -> str | None:
        return None if valor is None else valor.lower()

    def tiene_filtro(self) -> bool:
        # El tipo de cliente solo acota: por sí solo devolvería media cartera.
        filtros = (
            self.identificacion,
            self.nombre,
            self.telefono,
            self.email,
            self.estado,
            self.id_agencia_registro,
            self.numero_anterior,
        )
        return any(f is not None for f in filtros)


CampoRevelable = Literal[
    "identificacion",
    "email",
    "telefonoCelular",
    "telefonoConvencional",
    "correosSecundarios",
    "fechaNacimiento",
    "direcciones",
]


class SolicitudDesafio(CamelModel):
    """Campos que se quieren ver: el código obtenido solo servirá para ellos."""

    model_config = ConfigDict(extra="forbid")

    campos: list[CampoRevelable] = Field(min_length=1, max_length=7)

    @field_validator("campos")
    @classmethod
    def sin_repetidos(cls, valor: list[str]) -> list[str]:
        if len(set(valor)) != len(valor):
            raise ValueError("Cada campo se pide una sola vez.")
        return valor


class DesafioRevelacion(CamelModel):
    """Desafío MFA de WorkOS para el factor TOTP del usuario de la sesión."""

    id_desafio: str | None = None
    # Firma que ata el desafío a esta acción, cliente y campos (core/security/mfa.py).
    comprobante: str | None = None
    expira_en: str | None = None  # ISO 8601
    # False mientras REVELACION_EXIGE_MFA esté apagado: se revela sin código.
    requiere_codigo: bool = True


class SolicitudRevelacion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    campos: list[CampoRevelable] = Field(min_length=1, max_length=7)
    id_desafio: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_]+$"
    )
    codigo: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    comprobante: str | None = Field(
        default=None, max_length=200, pattern=r"^[0-9]{1,12}\.[A-Za-z0-9_-]{20,100}$"
    )

    @field_validator("campos")
    @classmethod
    def sin_repetidos(cls, valor: list[str]) -> list[str]:
        if len(set(valor)) != len(valor):
            raise ValueError("Cada campo se pide una sola vez.")
        return valor


class Revelacion(CamelModel):
    """Solo los campos pedidos; los demás quedan null."""

    identificacion: str | None = None
    email: str | None = None
    telefono_celular: str | None = None
    telefono_convencional: str | None = None
    correos_secundarios: list[str] | None = None
    fecha_nacimiento: date | None = None
    direcciones: list[Direccion] | None = None


class PageCliente(CamelModel):
    items: list[Cliente]
    page: int
    page_size: int
    total: int


class ClienteHistorial(CamelModel):
    """Registro inmutable de ClientesHis (CLI-07)."""

    id_historial: int
    tipo_operacion: str
    campo_modificado: str
    valor_anterior: str | None = None
    valor_nuevo: str | None = None
    modificado_por: int
    direccion_ip: str = Field(alias="direccionIP")
    fecha_modificacion: datetime
    observaciones: str
    # Solicitud E0-08 que aprobó el cambio sensible (E5-04).
    id_solicitud: int | None = None


class PageClienteHistorial(CamelModel):
    items: list[ClienteHistorial]
    page: int
    page_size: int
    total: int


class CuentaPerfil(CamelModel):
    id_cuenta: int
    numero_cuenta: NumeroProtegido
    id_cliente: int
    id_agencia: str
    id_producto: int
    tipo_cuenta: str
    id_moneda: MonedaUsd
    saldo: Money
    saldo_retenido: Money
    saldo_disponible: Money
    estado: EstadoCuenta
    fecha_apertura: datetime
    fecha_ultimo_movimiento: datetime | None = None
    fecha_cierre: datetime | None = None

    @field_validator("estado", mode="before")
    @classmethod
    def estado_publico(cls, valor: str) -> str:
        return valor.upper()


class TarjetaPerfil(Tarjeta):
    """Datos de tarjeta con número enmascarado; nunca incluye PAN ni hash."""


class CreditoPerfil(CamelModel):
    id_solicitud: int
    numero_solicitud: str
    tipo_credito: str
    monto_desembolsado: Money | None = None
    saldo_capital: Money | None = None
    proxima_cuota: date | None = None
    estado: str


class ClientePerfil(CamelModel):
    cliente: Cliente
    riesgo_vigente: Riesgo | None = None
    cuentas: list[CuentaPerfil] = Field(default_factory=list)
    tarjetas: list[TarjetaPerfil] = Field(default_factory=list)
    creditos: list[CreditoPerfil] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# E5-04 · Correos del cliente
# ---------------------------------------------------------------------------


class ClienteEmailNuevo(CamelModel):
    """Body de POST /api/v1/clientes/{idCliente}/emails."""

    model_config = ConfigDict(extra="forbid")

    email: Annotated[EmailCliente, CORREO]
    etiqueta: Annotated[
        str, Field(min_length=1, max_length=30, pattern=r"^[^\x00-\x1f\x7f]+$")
    ]

    @field_validator("email")
    @classmethod
    def email_minusculas(cls, valor: str) -> str:
        return valor.lower()

    @field_validator("etiqueta")
    @classmethod
    def etiqueta_con_texto(cls, valor: str) -> str:
        if not valor.strip():
            raise ValueError("La etiqueta no puede quedar vacía.")
        return valor


class ClienteEmail(CamelModel):
    """Correo secundario activo; quién lo creó o verificó queda solo en la base."""

    id_cliente_email: int
    email: str
    etiqueta: str
    verificado: bool
    fecha_verificacion: datetime | None = None
    fecha_creacion: datetime


class VerificacionEmail(CamelModel):
    """Marca manual del personal sobre el correo principal (no se envía correo)."""

    email_verificado: bool
    fecha_email_verificado: datetime
