"""Contratos de garantes, bienes y vinculación a solicitudes (E9-05)."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.api.validaciones import CORREO, NOMBRE
from app.modules.clientes.schemas import EmailCliente

Id = Annotated[int, Field(strict=True, gt=0, le=2147483647)]
Nombre = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    NOMBRE,
]
Texto = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
]


class GaranteCreate(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: Id | None = None
    es_externo: Annotated[bool, Field(strict=True)]
    tipo_documento: Annotated[str, Field(pattern=r"^[A-Z0-9]{1,10}$")] | None = None
    codigo_pais_emision: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    identificacion: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=5,
                max_length=13,
                pattern=r"^[A-Za-z0-9]+$",
            ),
        ]
        | None
    ) = None
    nombres: Nombre | None = None
    apellidos: Nombre | None = None
    fecha_nacimiento: date | None = None
    telefono_celular: (
        Annotated[str, StringConstraints(pattern=r"^\+?[0-9]{7,15}$")] | None
    ) = None
    email: Annotated[EmailCliente, CORREO] | None = None
    ingreso_mensual: (
        Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2), ValidarDecimal]
        | None
    ) = None
    consentimiento_datos: Annotated[bool, Field(strict=True)] = False

    def validar_origen(self) -> None:
        if self.es_externo == (self.id_cliente is not None):
            raise problema(
                422,
                "ORIGEN_INVALIDO",
                "Seleccione un cliente existente o registre un garante externo.",
            )
        if self.es_externo and not all(
            (
                self.tipo_documento,
                self.identificacion,
                self.nombres,
                self.fecha_nacimiento,
                self.telefono_celular,
            )
        ):
            raise problema(
                422,
                "DATOS_GARANTE_REQUERIDOS",
                "Complete la identidad y el contacto del garante externo.",
            )


class GaranteBienCreate(CamelModel):
    model_config = ConfigDict(extra="forbid")

    tipo_bien: Literal["Inmueble", "Vehiculo", "Otro"]
    descripcion: Texto
    valor_avaluo: Annotated[
        Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]
    gravamen: Literal["Libre", "Hipotecado", "Prendado"] = "Libre"
    tiene_escritura: Annotated[bool, Field(strict=True)] = False
    numero_escritura: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
        ]
        | None
    ) = None
    notaria: Nombre | None = None
    fecha_escritura: date | None = None
    registro_propiedad: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
        ]
        | None
    ) = None

    def validar_escritura(self) -> None:
        if (self.tipo_bien == "Inmueble" or self.tiene_escritura) and not all(
            (
                self.tiene_escritura,
                self.numero_escritura,
                self.notaria,
                self.fecha_escritura,
                self.registro_propiedad,
            )
        ):
            raise problema(
                422,
                "ESCRITURA_INCOMPLETA",
                "Complete los datos de la escritura del bien.",
            )


class VincularGaranteRequest(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_garante: Id


def validar_vinculo(
    *,
    mismo_deudor: bool,
    nacimiento: date,
    hoy: date,
    consentimiento_vigente: bool,
    creditos_vigentes: int,
    max_creditos: int,
) -> None:
    if mismo_deudor:
        raise problema(
            422, "GARANTE_ES_DEUDOR", "El solicitante no puede ser su propio garante."
        )
    edad = (
        hoy.year
        - nacimiento.year
        - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))
    )
    if edad < 18:
        raise problema(422, "GARANTE_MENOR_EDAD", "El garante debe ser mayor de edad.")
    if not consentimiento_vigente:
        raise problema(
            422,
            "CONSENTIMIENTO_GARANTE_REQUERIDO",
            "El garante debe tener consentimiento registrado.",
        )
    if creditos_vigentes >= max_creditos:
        raise problema(
            422,
            "GARANTE_EXCEDE_LIMITE",
            "El garante alcanzó el máximo de créditos respaldados.",
        )
