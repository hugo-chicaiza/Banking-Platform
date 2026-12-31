"""Definiciones de campos administradas en la entidad en curso."""

from decimal import Decimal
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Request
from pydantic import ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.database.db import cooperativa
from app.core.security.auth import Rol, Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.parametros.campos_adicionales import Tipo, entidad_sesion

Ambito = Literal["PRODUCTO", "CLIENTE", "EMPRESA", "GARANTIA", "OFICINA", "CANAL"]
Limite = Annotated[Decimal, ValidarDecimal, Field(max_digits=18, decimal_places=4)]
Administrador = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
router = APIRouter(prefix="/campos-adicionales")


class AccesoCampo(CamelModel):
    model_config = ConfigDict(extra="forbid")
    rol: Rol
    puede_editar: bool = False


class NuevaDefinicionCampo(CamelModel):
    model_config = ConfigDict(extra="forbid")
    clave: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,48}$")]
    etiqueta: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    tipo: Tipo
    obligatorio: bool = False
    es_personal: bool
    finalidad: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
        ]
        | None
    ) = None
    longitud_maxima: Annotated[int, Field(ge=1, le=1000)] | None = None
    minimo: Limite | None = None
    maximo: Limite | None = None
    roles: Annotated[list[AccesoCampo], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def validar_configuracion(self) -> Self:
        if self.es_personal != (self.finalidad is not None):
            raise ValueError(
                "Indica una finalidad solo para campos con datos personales."
            )
        if len({p.rol for p in self.roles}) != len(self.roles):
            raise ValueError("Un rol solo puede aparecer una vez.")
        if self.obligatorio and not any(p.puede_editar for p in self.roles):
            raise ValueError("Un campo obligatorio necesita al menos un rol editor.")
        if self.longitud_maxima is not None and self.tipo != "TEXTO":
            raise ValueError("El límite de longitud se aplica al texto.")
        limites = [v for v in (self.minimo, self.maximo) if v is not None]
        if limites and self.tipo not in ("ENTERO", "DECIMAL"):
            raise ValueError("Los límites mínimo y máximo se aplican a números.")
        if self.tipo == "ENTERO" and any(v != v.to_integral_value() for v in limites):
            raise ValueError("Para un campo entero los límites deben ser enteros.")
        if (
            self.minimo is not None
            and self.maximo is not None
            and self.minimo > self.maximo
        ):
            raise ValueError("El mínimo debe ser menor o igual al máximo.")
        return self


class CampoCreado(CamelModel):
    id_campo: int


_DISPONIBLE = text("SELECT OBJECT_ID(N'Parametros.CampoAdicional',N'U')")
_EXISTE = text("""
    SELECT 1 FROM Parametros.CampoAdicional WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND Ambito=:ambito AND Clave=:clave
""")
_DEFINIR = text("""
    INSERT Parametros.CampoAdicional
        (IdEntidad,Ambito,Clave,Etiqueta,Tipo,Obligatorio,EsPersonal,Finalidad,LongitudMaxima,Minimo,Maximo)
    OUTPUT inserted.IdCampo
    VALUES
        (:entidad,:ambito,:clave,:etiqueta,:tipo,:obligatorio,:es_personal,:finalidad,:longitud_maxima,:minimo,:maximo)
""")
_ASIGNAR = text("""
    INSERT Parametros.CampoRol (IdEntidad,IdCampo,Rol,PuedeEditar)
    VALUES (:entidad,:campo,:rol,:puede_editar)
""")


@router.post("/{ambito}", status_code=201, openapi_extra={"x-roles": ["ADMIN"]})
def crear(
    ambito: Ambito,
    datos: NuevaDefinicionCampo,
    usuario: Administrador,
    conn: Db,
    request: Request,
) -> CampoCreado:
    entidad = entidad_sesion()
    parametros = {
        **datos.model_dump(exclude={"roles"}),
        "entidad": entidad,
        "ambito": ambito,
    }
    with (
        auditar(
            "CREAR",
            "Parametros.CampoAdicional",
            usuario,
            ip_cliente(request.scope),
            "Definición de campo adicional",
        ) as auditado,
        conn.begin(),
    ):
        if conn.execute(_DISPONIBLE).scalar() is None:
            raise problema(
                503,
                "CAMPOS_NO_DISPONIBLES",
                "Los campos adicionales no están instalados.",
            )
        if conn.execute(_EXISTE, parametros).scalar() is not None:
            raise problema(
                409,
                "CAMPO_YA_DEFINIDO",
                "Ya existe un campo con esa clave en el ámbito.",
            )
        id_campo = int(conn.execute(_DEFINIR, parametros).scalar_one())
        conn.execute(
            _ASIGNAR,
            [
                {"entidad": entidad, "campo": id_campo, **p.model_dump()}
                for p in datos.roles
            ],
        )
        auditado.id_registro = str(id_campo)
        auditado.confirmar(
            conn,
            cambios={
                "ambito": ambito,
                "clave": datos.clave,
                "esPersonal": datos.es_personal,
            },
        )
    return CampoCreado(id_campo=id_campo)
