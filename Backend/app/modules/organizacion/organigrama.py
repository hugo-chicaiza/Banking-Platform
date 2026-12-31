"""PAR-I06 · Organigrama, cargos con vigencia, ocupaciones y encargos temporales.

SeguridadDB. La entidad la fijan la sesión y el aislamiento (IdEntidad por DEFAULT).
Solapes y ciclos los impiden los disparadores de la base. Sin DELETE: se cierra una
vigencia o se revoca un encargo.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import (
    Connection,
    Date,
    DateTime,
    column,
    func,
    insert,
    literal,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import seguridad
from app.core.database.entidad import id_actual
from app.core.security.auth import ROLES, Usuario, require_auth, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.aprobaciones import reemplazo
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.parametros.service import hoy

_UNIDAD = table(
    "Unidad",
    column("IdEntidad"),
    column("IdUnidad"),
    column("Codigo"),
    column("Nombre"),
    column("IdUnidadSuperior"),
    column("Estado"),
    schema="Organizacion",
)
_CARGO = table(
    "Cargo",
    column("IdEntidad"),
    column("IdCargo"),
    column("IdUnidad"),
    column("Codigo"),
    column("Nombre"),
    column("Funciones"),
    column("Responsabilidades"),
    column("PerfilRequerido"),
    column("EsCritico"),
    column("IdCargoSubrogante"),
    column("VigenciaDesde", Date),
    column("VigenciaHasta", Date),
    schema="Organizacion",
)
_OCUPACION = table(
    "Ocupacion",
    column("IdEntidad"),
    column("IdOcupacion"),
    column("IdCargo"),
    column("UsuarioID"),
    column("Desde", Date),
    column("Hasta", Date),
    schema="Organizacion",
)
ENCARGO = table(
    "Encargo",
    column("IdEntidad"),
    column("IdEncargo"),
    column("IdDelegante"),
    column("IdSustituto"),
    column("Desde", Date),
    column("Hasta", Date),
    column("Motivo"),
    column("CreadoPor"),
    column("AprobadoPor"),
    column("RevocadoPor"),
    column("FechaRevocacionUTC", DateTime),
    column("FechaAvisoFinUTC", DateTime),
    schema="Organizacion",
)
_USUARIO = table(
    "Usuarios",
    column("IdEntidad"),
    column("UsuarioID"),
    column("Nombres"),
    column("Apellidos"),
    column("Estado"),
    column("RolesWorkOS"),
    schema="Organizacion",
)

# Errores que lanza la base (migración 202612291000) y choques de clave
_ERRORES_BD = {
    "58061": ("JERARQUIA_CIRCULAR", "La jerarquía de unidades no admite ciclos."),
    "58062": ("OCUPACION_SOLAPADA", "La persona ya ocupa un cargo en ese rango."),
    "58063": ("ENCARGO_SOLAPADO", "El delegante ya tiene un encargo en ese rango."),
    "58064": (
        "ENCARGO_ENCADENADO",
        "Un ausente no puede reemplazar ni encadenar encargos.",
    ),
    "58065": ("ORGANIGRAMA_OCUPADO", "Otro cambio está en curso; reintente."),
    # Interbloqueo: dos altas solapadas a la vez
    "1205": ("ORGANIGRAMA_OCUPADO", "Otro cambio está en curso; reintente."),
    "2627": ("CODIGO_DUPLICADO", "Ya existe un registro con ese código."),
    "2601": ("CODIGO_DUPLICADO", "Ya existe un registro con ese código."),
    "547": ("DATOS_INCOMPATIBLES", "Las referencias o fechas no son válidas."),
}
_DIAS_AVISO = 30
CODIGO_ENCARGO, TIPO_ENCARGO = "ORG-ENCARGO", "Encargo"
MAX_DIAS_ENCARGO = 90  # plazo máximo de un encargo, contando ambos extremos

Codigo = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z0-9_-]{1,20}$")
]
Nombre = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Texto = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
Referencia = Annotated[int, Field(gt=0, le=2147483647)]


class _Entrada(CamelModel):
    model_config = ConfigDict(extra="forbid")


class UnidadCambio(_Entrada):
    nombre: Nombre
    id_unidad_superior: Referencia | None = None
    estado: Literal["A", "I"] = "A"


class UnidadAlta(UnidadCambio):
    codigo: Codigo


class Unidad(CamelModel):
    id_unidad: int
    codigo: str
    nombre: str
    id_unidad_superior: int | None
    estado: str


class CargoCambio(_Entrada):
    id_unidad: Referencia
    nombre: Nombre
    funciones: Texto
    responsabilidades: Texto
    perfil_requerido: Texto
    es_critico: bool
    id_cargo_subrogante: Referencia | None = None
    vigencia_desde: date
    vigencia_hasta: date | None = None

    @model_validator(mode="after")
    def coherente(self) -> "CargoCambio":
        if self.es_critico and self.id_cargo_subrogante is None:
            raise ValueError("Un puesto crítico exige su cargo subrogante.")
        if self.vigencia_hasta and self.vigencia_hasta < self.vigencia_desde:
            raise ValueError("La vigencia termina antes de empezar.")
        return self


class CargoAlta(CargoCambio):
    codigo: Codigo


class Ocupante(CamelModel):
    id_ocupacion: int
    usuario_id: int
    nombre: str
    desde: date
    hasta: date | None


class Cargo(CamelModel):
    id_cargo: int
    id_unidad: int
    codigo: str
    nombre: str
    funciones: str
    responsabilidades: str
    perfil_requerido: str
    es_critico: bool
    id_cargo_subrogante: int | None
    vigencia_desde: date
    vigencia_hasta: date | None
    ocupantes: list[Ocupante] = Field(default_factory=list)


class Organigrama(CamelModel):
    fecha: date
    unidades: list[Unidad]
    cargos: list[Cargo]


class OcupacionAlta(_Entrada):
    id_cargo: Referencia
    usuario_id: Referencia
    desde: date
    hasta: date | None = None

    @model_validator(mode="after")
    def rango(self) -> "OcupacionAlta":
        if self.hasta and self.hasta < self.desde:
            raise ValueError("El rango termina antes de empezar.")
        return self


class OcupacionCierre(_Entrada):
    hasta: date


class Ocupacion(CamelModel):
    id_ocupacion: int
    id_cargo: int
    usuario_id: int
    desde: date
    hasta: date | None


class EncargoAlta(_Entrada):
    id_delegante: Referencia
    id_sustituto: Referencia
    desde: date
    hasta: date
    motivo: Motivo

    @model_validator(mode="after")
    def coherente(self) -> "EncargoAlta":
        if self.id_delegante == self.id_sustituto:
            raise ValueError("El reemplazo debe ser otra persona.")
        if self.hasta < self.desde:
            raise ValueError("El rango termina antes de empezar.")
        if (self.hasta - self.desde).days >= MAX_DIAS_ENCARGO:
            raise ValueError(f"El encargo no puede superar {MAX_DIAS_ENCARGO} días.")
        return self


class Encargo(CamelModel):
    id_encargo: int
    id_delegante: int
    delegante: str
    id_sustituto: int
    sustituto: str
    desde: date
    hasta: date
    motivo: str
    estado: Literal["Programado", "Vigente", "Terminado", "Revocado"]


class MiEncargoVigente(CamelModel):
    id_encargo: int
    id_delegante: int
    delegante: str
    hasta: date
    acciones: list[str]


router = APIRouter(
    prefix="/organizacion",
    tags=["organizacion"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth)],
)
Db = Annotated[Connection, Depends(seguridad)]
Administra = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Consulta = Annotated[Usuario, Depends(require_roles("ADMIN", "SUPERVISOR", "AUDITOR"))]
CualquierRol = Annotated[Usuario, Depends(require_roles(*ROLES))]
Id = Annotated[int, Path(gt=0, le=2147483647)]


@contextmanager
def traducir_rechazos() -> Iterator[None]:
    """Los rechazos de la base salen como 409 con su código."""
    try:
        yield
    except DBAPIError as error:
        texto = str(error.orig)
        for numero, (codigo, mensaje) in _ERRORES_BD.items():
            if f"({numero})" in texto:
                raise problema(409, codigo, mensaje) from None
        raise


@contextmanager
def _operacion(
    accion: str,
    tabla: str,
    usuario: Usuario,
    request: Request,
    conn: Connection,
    id_registro: str | None = None,
) -> Iterator[Any]:
    """Transacción auditada; los rechazos de la base salen como 409 con su código."""
    with (
        auditar(
            accion,
            tabla,
            usuario,
            ip_cliente(request.scope),
            "PAR-I06",
            id_registro,
        ) as registro,
        traducir_rechazos(),
        conn.begin(),
    ):
        yield registro


def _de_la_entidad(tabla_o_alias: Any) -> Any:
    """Además del aislamiento de la base, cada lectura filtra su entidad."""
    return tabla_o_alias.c.IdEntidad == id_actual()


def _cargo_bloqueado(conn: Connection, id_: int) -> Any:
    """Serializa los cambios de vigencia del cargo y de sus ocupaciones."""
    return _fila(
        conn,
        select(_CARGO)
        .with_hint(_CARGO, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        .where(_de_la_entidad(_CARGO), _CARGO.c.IdCargo == id_),
        "CARGO_NO_ENCONTRADO",
    )


def _confirmar(
    registro: Any,
    conn: Connection,
    despues: CamelModel,
    antes: CamelModel | None = None,
) -> None:
    """El evento queda en la misma transacción: sin auditoría no hay cambio."""
    registro.confirmar(
        conn,
        cambios={
            "antes": antes.model_dump(mode="json", by_alias=True) if antes else None,
            "despues": despues.model_dump(mode="json", by_alias=True),
        },
    )


def _nombre(fila: Any) -> str:
    return " ".join(
        str(fila[k] or "").strip() for k in ("Nombres", "Apellidos")
    ).strip()


def exigir_usuario(conn: Connection, id_: int) -> Any:
    """Solo ve usuarios de su entidad (aislamiento): otro id no existe."""
    fila = (
        conn.execute(
            select(_USUARIO).where(
                _de_la_entidad(_USUARIO), _USUARIO.c.UsuarioID == id_
            )
        )
        .mappings()
        .first()
    )
    if fila is None or fila["Estado"] != "Activo":
        raise problema(422, "USUARIO_NO_DISPONIBLE", "El usuario no está activo.")
    return fila


def _es_persona() -> Any:
    """`sys` es la cuenta del sistema, no una persona."""
    clave = column("KeyUsuario")
    return or_(clave.is_(None), clave != "sys")


def exigir_persona(conn: Connection, id_: int) -> None:
    """Como `exigir_usuario`, y además no es la cuenta del sistema."""
    exigir_usuario(conn, id_)
    persona = select(_USUARIO.c.UsuarioID).where(
        _de_la_entidad(_USUARIO), _USUARIO.c.UsuarioID == id_, _es_persona()
    )
    if conn.execute(persona).first() is None:
        raise problema(422, "USUARIO_NO_DISPONIBLE", "El usuario no está activo.")


def _ocupaciones_vigentes(fecha: date | None) -> Any:
    """Cargo vigente, ocupación vigente y persona activa a la fecha (hoy por defecto)."""
    corte = fecha or hoy()
    return (
        select(_OCUPACION.c.IdCargo, _OCUPACION.c.UsuarioID)
        .join_from(_OCUPACION, _CARGO, _CARGO.c.IdCargo == _OCUPACION.c.IdCargo)
        .join(_USUARIO, _USUARIO.c.UsuarioID == _OCUPACION.c.UsuarioID)
        .where(
            _de_la_entidad(_OCUPACION),
            _de_la_entidad(_CARGO),
            _de_la_entidad(_USUARIO),
            _USUARIO.c.Estado == "Activo",
            _CARGO.c.VigenciaDesde <= corte,
            or_(_CARGO.c.VigenciaHasta.is_(None), _CARGO.c.VigenciaHasta >= corte),
            _OCUPACION.c.Desde <= corte,
            or_(_OCUPACION.c.Hasta.is_(None), _OCUPACION.c.Hasta >= corte),
        )
    )


def ocupantes_de(
    conn: Connection, id_cargo: int, fecha: date | None = None
) -> set[int]:
    """Quién ocupa un cargo hoy. Vacío si el cargo no rige o es de otra entidad."""
    consulta = _ocupaciones_vigentes(fecha).where(_OCUPACION.c.IdCargo == id_cargo)
    return {fila.UsuarioID for fila in conn.execute(consulta)}


def cargos_de(conn: Connection, usuario_id: int, fecha: date | None = None) -> set[int]:
    """Qué cargos ocupa hoy un usuario."""
    consulta = _ocupaciones_vigentes(fecha).where(_OCUPACION.c.UsuarioID == usuario_id)
    return {fila.IdCargo for fila in conn.execute(consulta)}


@dataclass(frozen=True)
class Nombres:
    usuarios: dict[int, str] = field(default_factory=dict)
    cargos: dict[int, str] = field(default_factory=dict)

    def de(self, usuario: int | None, cargo: int | None) -> str | None:
        """El de la persona o el del cargo. None si no hay o no es de esta entidad."""
        if usuario is not None:
            return self.usuarios.get(usuario)
        return None if cargo is None else self.cargos.get(cargo)


def _personas() -> Any:
    nombre = func.trim(func.concat(_USUARIO.c.Nombres, " ", _USUARIO.c.Apellidos))
    return select(
        literal("usuario").label("tipo"),
        _USUARIO.c.UsuarioID.label("id"),
        nombre.label("nombre"),
    ).where(_de_la_entidad(_USUARIO))


def _puestos() -> Any:
    return select(
        literal("cargo").label("tipo"),
        _CARGO.c.IdCargo.label("id"),
        _CARGO.c.Nombre.label("nombre"),
    ).where(_de_la_entidad(_CARGO))


def nombres_de(conn: Connection, usuarios: set[int], cargos: set[int]) -> Nombres:
    """En una sola consulta. También los ya inactivos: los pide el historial."""
    nombres = Nombres()
    if not usuarios and not cargos:
        return nombres
    filas = conn.execute(
        _personas()
        .where(_USUARIO.c.UsuarioID.in_(sorted(usuarios)))
        .union_all(_puestos().where(_CARGO.c.IdCargo.in_(sorted(cargos))))
    )
    for tipo, id_, nombre in filas:
        (nombres.usuarios if tipo == "usuario" else nombres.cargos)[id_] = nombre
    return nombres


def buscar_responsables(conn: Connection, q: str, limite: int) -> list[Any]:
    """Personas activas y cargos vigentes con alguien hoy, por nombre."""
    ocupados = _ocupaciones_vigentes(None).subquery()
    opciones = (
        _personas()
        .where(_USUARIO.c.Estado == "Activo", _es_persona())
        .union_all(_puestos().where(_CARGO.c.IdCargo.in_(select(ocupados.c.IdCargo))))
        .subquery()
    )
    return _por_nombre(conn, opciones, q, limite)


def buscar_personas(
    conn: Connection, q: str, limite: int, *condiciones: Any
) -> list[Any]:
    """Solo personas, por nombre; quién cuenta lo dicen las `condiciones`."""
    opciones = _personas().where(_es_persona(), *condiciones).subquery()
    return _por_nombre(conn, opciones, q, limite)


def _por_nombre(conn: Connection, opciones: Any, q: str, limite: int) -> list[Any]:
    patron = q
    for comodin in ("\\", "%", "_", "["):
        patron = patron.replace(comodin, "\\" + comodin)
    return list(
        conn.execute(
            select(opciones)
            .where(opciones.c.nombre.like(f"%{patron}%", escape="\\"))
            .order_by(opciones.c.nombre, opciones.c.tipo, opciones.c.id)
            .limit(limite)
        ).mappings()
    )


def _fila(conn: Connection, consulta: Any, codigo: str) -> Any:
    fila = conn.execute(consulta).mappings().first()
    if fila is None:
        raise problema(404, codigo, "El registro no existe.")
    return fila


def _unidad(conn: Connection, id_: int) -> Unidad:
    f = _fila(
        conn,
        select(_UNIDAD).where(_de_la_entidad(_UNIDAD), _UNIDAD.c.IdUnidad == id_),
        "UNIDAD_NO_ENCONTRADA",
    )
    return Unidad(
        id_unidad=f["IdUnidad"],
        codigo=f["Codigo"],
        nombre=f["Nombre"],
        id_unidad_superior=f["IdUnidadSuperior"],
        estado=f["Estado"],
    )


def _cargo(f: Any, ocupantes: list[Ocupante] | None = None) -> Cargo:
    return Cargo(
        id_cargo=f["IdCargo"],
        id_unidad=f["IdUnidad"],
        codigo=f["Codigo"],
        nombre=f["Nombre"],
        funciones=f["Funciones"],
        responsabilidades=f["Responsabilidades"],
        perfil_requerido=f["PerfilRequerido"],
        es_critico=f["EsCritico"],
        id_cargo_subrogante=f["IdCargoSubrogante"],
        vigencia_desde=f["VigenciaDesde"],
        vigencia_hasta=f["VigenciaHasta"],
        ocupantes=ocupantes or [],
    )


def _valores_unidad(datos: UnidadCambio) -> dict[str, Any]:
    return {
        "Nombre": datos.nombre,
        "IdUnidadSuperior": datos.id_unidad_superior,
        "Estado": datos.estado,
    }


def _valores_cargo(datos: CargoCambio) -> dict[str, Any]:
    return {
        "IdUnidad": datos.id_unidad,
        "Nombre": datos.nombre,
        "Funciones": datos.funciones,
        "Responsabilidades": datos.responsabilidades,
        "PerfilRequerido": datos.perfil_requerido,
        "EsCritico": datos.es_critico,
        "IdCargoSubrogante": datos.id_cargo_subrogante,
        "VigenciaDesde": datos.vigencia_desde,
        "VigenciaHasta": datos.vigencia_hasta,
    }


@router.get("/organigrama", response_model=Organigrama)
def consultar_organigrama(
    request: Request,
    usuario: Consulta,
    conn: Db,
    fecha: Annotated[date | None, Query()] = None,
) -> Organigrama:
    """Estructura vigente a la fecha: unidades, cargos, subrogantes y ocupantes."""
    corte = fecha or hoy()
    with _operacion(
        "ORG_ORGANIGRAMA_CONSULTA", "Organizacion.Unidad", usuario, request, conn
    ):
        unidades = (
            conn.execute(
                select(_UNIDAD)
                .where(_de_la_entidad(_UNIDAD), _UNIDAD.c.Estado == "A")
                .order_by(_UNIDAD.c.Codigo)
            )
            .mappings()
            .all()
        )
        cargos = (
            conn.execute(
                select(_CARGO)
                .where(
                    _de_la_entidad(_CARGO),
                    _CARGO.c.VigenciaDesde <= corte,
                    or_(
                        _CARGO.c.VigenciaHasta.is_(None),
                        _CARGO.c.VigenciaHasta >= corte,
                    ),
                )
                .order_by(_CARGO.c.Codigo)
            )
            .mappings()
            .all()
        )
        ocupaciones = (
            conn.execute(
                select(_OCUPACION, _USUARIO.c.Nombres, _USUARIO.c.Apellidos)
                .join_from(
                    _OCUPACION,
                    _USUARIO,
                    _USUARIO.c.UsuarioID == _OCUPACION.c.UsuarioID,
                )
                .where(
                    _de_la_entidad(_OCUPACION),
                    _de_la_entidad(_USUARIO),
                    _OCUPACION.c.Desde <= corte,
                    or_(_OCUPACION.c.Hasta.is_(None), _OCUPACION.c.Hasta >= corte),
                )
            )
            .mappings()
            .all()
        )
    ocupantes: dict[int, list[Ocupante]] = {}
    for f in ocupaciones:
        ocupantes.setdefault(f["IdCargo"], []).append(
            Ocupante(
                id_ocupacion=f["IdOcupacion"],
                usuario_id=f["UsuarioID"],
                nombre=_nombre(f),
                desde=f["Desde"],
                hasta=f["Hasta"],
            )
        )
    return Organigrama(
        fecha=corte,
        unidades=[
            Unidad(
                id_unidad=u["IdUnidad"],
                codigo=u["Codigo"],
                nombre=u["Nombre"],
                id_unidad_superior=u["IdUnidadSuperior"],
                estado=u["Estado"],
            )
            for u in unidades
        ],
        cargos=[_cargo(c, ocupantes.get(c["IdCargo"])) for c in cargos],
    )


@router.post("/unidades", status_code=201, response_model=Unidad)
def crear_unidad(
    datos: UnidadAlta, request: Request, usuario: Administra, conn: Db
) -> Unidad:
    with _operacion(
        "ORG_UNIDAD_CREADA", "Organizacion.Unidad", usuario, request, conn
    ) as registro:
        conn.execute(
            insert(_UNIDAD).values(Codigo=datos.codigo, **_valores_unidad(datos))
        )
        id_ = conn.execute(
            select(_UNIDAD.c.IdUnidad).where(
                _de_la_entidad(_UNIDAD), _UNIDAD.c.Codigo == datos.codigo
            )
        ).scalar_one()
        registro.id_registro = str(id_)
        creada = _unidad(conn, id_)
        _confirmar(registro, conn, creada)
        return creada


@router.put("/unidades/{id_unidad}", response_model=Unidad)
def editar_unidad(
    id_unidad: Id,
    datos: UnidadCambio,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> Unidad:
    with _operacion(
        "ORG_UNIDAD_EDITADA",
        "Organizacion.Unidad",
        usuario,
        request,
        conn,
        str(id_unidad),
    ) as registro:
        antes = _unidad(conn, id_unidad)
        conn.execute(
            update(_UNIDAD)
            .where(_UNIDAD.c.IdUnidad == id_unidad)
            .values(**_valores_unidad(datos))
        )
        despues = _unidad(conn, id_unidad)
        _confirmar(registro, conn, despues, antes)
        return despues


@router.post("/cargos", status_code=201, response_model=Cargo)
def crear_cargo(
    datos: CargoAlta, request: Request, usuario: Administra, conn: Db
) -> Cargo:
    with _operacion(
        "ORG_CARGO_CREADO", "Organizacion.Cargo", usuario, request, conn
    ) as registro:
        _unidad(conn, datos.id_unidad)
        conn.execute(
            insert(_CARGO).values(Codigo=datos.codigo, **_valores_cargo(datos))
        )
        fila = _fila(
            conn,
            select(_CARGO).where(
                _de_la_entidad(_CARGO), _CARGO.c.Codigo == datos.codigo
            ),
            "CARGO_NO_ENCONTRADO",
        )
        registro.id_registro = str(fila["IdCargo"])
        creado = _cargo(fila)
        _confirmar(registro, conn, creado)
        return creado


@router.put("/cargos/{id_cargo}", response_model=Cargo)
def editar_cargo(
    id_cargo: Id,
    datos: CargoCambio,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> Cargo:
    consulta = select(_CARGO).where(
        _de_la_entidad(_CARGO), _CARGO.c.IdCargo == id_cargo
    )
    with _operacion(
        "ORG_CARGO_EDITADO",
        "Organizacion.Cargo",
        usuario,
        request,
        conn,
        str(id_cargo),
    ) as registro:
        antes = _cargo(_cargo_bloqueado(conn, id_cargo))
        _unidad(conn, datos.id_unidad)
        fin = datos.vigencia_hasta
        fuera = [_OCUPACION.c.Desde < datos.vigencia_desde]
        if fin:
            fuera += [_OCUPACION.c.Hasta.is_(None), _OCUPACION.c.Hasta > fin]
        if conn.execute(
            select(_OCUPACION.c.IdOcupacion).where(
                _de_la_entidad(_OCUPACION),
                _OCUPACION.c.IdCargo == id_cargo,
                or_(*fuera),
            )
        ).first():
            raise problema(
                409,
                "OCUPACIONES_FUERA_DE_VIGENCIA",
                "Cierre o ajuste antes las ocupaciones fuera de esa vigencia.",
            )
        conn.execute(
            update(_CARGO)
            .where(_CARGO.c.IdCargo == id_cargo)
            .values(**_valores_cargo(datos))
        )
        despues = _cargo(_fila(conn, consulta, "CARGO_NO_ENCONTRADO"))
        _confirmar(registro, conn, despues, antes)
        return despues


def _ocupacion(f: Any) -> Ocupacion:
    return Ocupacion(
        id_ocupacion=f["IdOcupacion"],
        id_cargo=f["IdCargo"],
        usuario_id=f["UsuarioID"],
        desde=f["Desde"],
        hasta=f["Hasta"],
    )


@router.post("/ocupaciones", status_code=201, response_model=Ocupacion)
def crear_ocupacion(
    datos: OcupacionAlta, request: Request, usuario: Administra, conn: Db
) -> Ocupacion:
    with _operacion(
        "ORG_OCUPACION_CREADA", "Organizacion.Ocupacion", usuario, request, conn
    ) as registro:
        cargo = _cargo_bloqueado(conn, datos.id_cargo)
        fin = cargo["VigenciaHasta"]
        if datos.desde < cargo["VigenciaDesde"] or (
            fin and (datos.hasta is None or datos.hasta > fin)
        ):
            raise problema(
                422, "CARGO_NO_VIGENTE", "El cargo no está vigente en ese rango."
            )
        exigir_usuario(conn, datos.usuario_id)
        conn.execute(
            insert(_OCUPACION).values(
                IdCargo=datos.id_cargo,
                UsuarioID=datos.usuario_id,
                Desde=datos.desde,
                Hasta=datos.hasta,
            )
        )
        fila = _fila(
            conn,
            select(_OCUPACION).where(
                _de_la_entidad(_OCUPACION),
                _OCUPACION.c.UsuarioID == datos.usuario_id,
                _OCUPACION.c.Desde == datos.desde,
            ),
            "OCUPACION_NO_ENCONTRADA",
        )
        registro.id_registro = str(fila["IdOcupacion"])
        creada = _ocupacion(fila)
        _confirmar(registro, conn, creada)
        return creada


@router.patch("/ocupaciones/{id_ocupacion}", response_model=Ocupacion)
def cerrar_ocupacion(
    id_ocupacion: Id,
    datos: OcupacionCierre,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> Ocupacion:
    consulta = select(_OCUPACION).where(
        _de_la_entidad(_OCUPACION), _OCUPACION.c.IdOcupacion == id_ocupacion
    )
    with _operacion(
        "ORG_OCUPACION_CERRADA",
        "Organizacion.Ocupacion",
        usuario,
        request,
        conn,
        str(id_ocupacion),
    ) as registro:
        fila = _fila(conn, consulta, "OCUPACION_NO_ENCONTRADA")
        cargo = _cargo_bloqueado(conn, fila["IdCargo"])
        # Releída con el cargo ya bloqueado: otro cierre pudo adelantarse
        fila = _fila(conn, consulta, "OCUPACION_NO_ENCONTRADA")
        if datos.hasta < fila["Desde"]:
            raise problema(422, "RANGO_INVALIDO", "El rango termina antes de empezar.")
        if fila["Hasta"] is not None and datos.hasta > fila["Hasta"]:
            raise problema(
                409,
                "OCUPACION_CERRADA",
                "Una ocupación cerrada no se reabre; registre otra.",
            )
        if cargo["VigenciaHasta"] and datos.hasta > cargo["VigenciaHasta"]:
            raise problema(
                422, "CARGO_NO_VIGENTE", "El cargo no está vigente en ese rango."
            )
        conn.execute(
            update(_OCUPACION)
            .where(_OCUPACION.c.IdOcupacion == id_ocupacion)
            .values(Hasta=datos.hasta)
        )
        despues = _ocupacion(_fila(conn, consulta, "OCUPACION_NO_ENCONTRADA"))
        _confirmar(registro, conn, despues, _ocupacion(fila))
        return despues


EstadoEncargo = Literal["Programado", "Vigente", "Terminado", "Revocado"]


def _estado(fila: Any, fecha: date) -> EstadoEncargo:
    if fila["FechaRevocacionUTC"] is not None:
        return "Revocado"
    if fecha < fila["Desde"]:
        return "Programado"
    return "Vigente" if fecha <= fila["Hasta"] else "Terminado"


def _encargos(conn: Connection, *condiciones: Any) -> list[Encargo]:
    delegante = _USUARIO.alias("d")
    sustituto = _USUARIO.alias("s")
    filas = (
        conn.execute(
            select(
                ENCARGO,
                delegante.c.Nombres,
                delegante.c.Apellidos,
                sustituto.c.Nombres.label("NombresSustituto"),
                sustituto.c.Apellidos.label("ApellidosSustituto"),
            )
            .join_from(
                ENCARGO, delegante, delegante.c.UsuarioID == ENCARGO.c.IdDelegante
            )
            .join(sustituto, sustituto.c.UsuarioID == ENCARGO.c.IdSustituto)
            .where(
                _de_la_entidad(ENCARGO),
                _de_la_entidad(delegante),
                _de_la_entidad(sustituto),
                *condiciones,
            )
            .order_by(ENCARGO.c.Desde.desc(), ENCARGO.c.IdEncargo.desc())
        )
        .mappings()
        .all()
    )
    fecha = hoy()
    return [
        Encargo(
            id_encargo=f["IdEncargo"],
            id_delegante=f["IdDelegante"],
            delegante=_nombre(f),
            id_sustituto=f["IdSustituto"],
            sustituto=_nombre(
                {
                    "Nombres": f["NombresSustituto"],
                    "Apellidos": f["ApellidosSustituto"],
                }
            ),
            desde=f["Desde"],
            hasta=f["Hasta"],
            motivo=f["Motivo"],
            estado=_estado(f, fecha),
        )
        for f in filas
    ]


@router.get("/encargos", response_model=list[Encargo])
def listar_encargos(request: Request, usuario: Consulta, conn: Db) -> list[Encargo]:
    with _operacion(
        "ORG_ENCARGO_CONSULTA", "Organizacion.Encargo", usuario, request, conn
    ):
        return _encargos(conn)


@router.get("/encargos/mios-vigentes", response_model=list[MiEncargoVigente])
def mis_encargos_vigentes(
    usuario: CualquierRol, response: Response
) -> list[MiEncargoVigente]:
    """Lo que el usuario puede decidir hoy como reemplazo, en su agencia operativa."""
    response.headers["Cache-Control"] = "no-store"
    return [
        MiEncargoVigente(
            id_encargo=d.id_encargo,
            id_delegante=d.delegante.id_interno,
            delegante=d.delegante.nombre or "",
            hasta=cast("date", d.hasta),
            acciones=acciones,
        )
        for d, acciones in reemplazo.mios(usuario)
    ]


@router.get("/encargos/avisos", response_model=list[Encargo])
def avisos_de_fin(request: Request, usuario: CualquierRol, conn: Db) -> list[Encargo]:
    """Encargos propios (como delegante o reemplazo) que terminaron en los últimos días."""
    propio = exigir_id_interno(usuario.interno())
    desde = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=_DIAS_AVISO)
    with _operacion(
        "ORG_ENCARGO_CONSULTA", "Organizacion.Encargo", usuario, request, conn
    ):
        return _encargos(
            conn,
            or_(ENCARGO.c.IdDelegante == propio, ENCARGO.c.IdSustituto == propio),
            ENCARGO.c.FechaAvisoFinUTC >= desde,
        )


@router.post("/encargos", status_code=202, response_model=SolicitudAceptada)
def solicitar_encargo(
    datos: EncargoAlta,
    request: Request,
    usuario: Administra,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    """El encargo se registra al aprobarlo otro administrador (ORG-ENCARGO) que no
    sea el delegante ni el reemplazo; hasta entonces no surte efecto."""
    if datos.id_sustituto == actor.id_interno:
        raise problema(
            403,
            "AUTOASIGNACION_NO_PERMITIDA",
            "Otra persona debe registrar su encargo.",
        )
    id_solicitud = cola.solicitar(
        actor,
        CODIGO_ENCARGO,
        Objetivo(TIPO_ENCARGO, f"{datos.id_delegante}-{datos.id_sustituto}", None),
        datos.model_dump(mode="json", by_alias=True),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.post("/encargos/{id_encargo}/revocar", response_model=Encargo)
def revocar_encargo(
    id_encargo: Id, request: Request, usuario: Administra, conn: Db
) -> Encargo:
    revocador = exigir_id_interno(usuario.interno())
    with _operacion(
        "ORG_ENCARGO_REVOCADO",
        "Organizacion.Encargo",
        usuario,
        request,
        conn,
        str(id_encargo),
    ) as registro:
        actual = _encargos(conn, ENCARGO.c.IdEncargo == id_encargo)
        if not actual:
            raise problema(404, "ENCARGO_NO_ENCONTRADO", "El registro no existe.")
        if actual[0].estado in ("Revocado", "Terminado"):
            raise problema(409, "ENCARGO_FINALIZADO", "El encargo ya terminó.")
        conn.execute(
            update(ENCARGO)
            .where(ENCARGO.c.IdEncargo == id_encargo)
            .values(
                RevocadoPor=revocador,
                FechaRevocacionUTC=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        despues = _encargos(conn, ENCARGO.c.IdEncargo == id_encargo)[0]
        _confirmar(registro, conn, despues, actual[0])
        return despues
