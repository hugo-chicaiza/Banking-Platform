"""Horarios de atención propios de la cooperativa para canales del catálogo común."""

from datetime import date
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_permiso, require_roles
from app.core.security.operador import auditar
from app.modules.parametros.service import hoy

router = APIRouter(prefix="/canales/{id_canal}")
ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]
Editor = Annotated[Usuario, Depends(require_roles("ADMIN"))]
LectorProductos = Annotated[Usuario, Depends(require_permiso("prd-consultar"))]
Db = Annotated[Connection, Depends(cooperativa)]
Canal = Annotated[int, Path(gt=0, le=2_147_483_647)]
DiaISO = Annotated[int, Field(ge=1, le=7, strict=True)]
_TABLA = "Canal.HorarioAtencion"


class Intervalo(CamelModel):
    model_config = ConfigDict(extra="forbid")

    abre_minuto: Annotated[int, Field(ge=0, le=1439, strict=True)] | None
    cierra_minuto: Annotated[int, Field(ge=1, le=1440, strict=True)] | None

    @model_validator(mode="after")
    def intervalo_valido(self) -> Self:
        if self.abre_minuto is None and self.cierra_minuto is None:
            return self
        if (
            self.abre_minuto is None
            or self.cierra_minuto is None
            or self.abre_minuto >= self.cierra_minuto
        ):
            raise ValueError(
                "Indique un intervalo válido o marque el día como cerrado."
            )
        return self


class OperacionCanal(CamelModel):
    codigo: str
    nombre: str
    permitido: bool


_OPERACIONES = text("""
    SELECT x.CodigoTipo AS codigo, t.Nombre AS nombre, x.Permitido AS permitido
    FROM Transacciones.TipoTransaccionCanal AS x
    JOIN Transacciones.TipoTransaccion AS t ON t.CodigoTipo=x.CodigoTipo
    WHERE x.IdCanal=:canal
    ORDER BY t.Nombre,x.CodigoTipo
""")


class DiaHorario(Intervalo):
    dia_iso: DiaISO


class SubproductoCanal(CamelModel):
    id_sub_producto: int
    producto: str
    subproducto: str
    cupo_vigente: bool


class ProductosCanal(CamelModel):
    fecha: date
    subproductos: list[SubproductoCanal]
    siguiente: int | None


_CANAL = text("SELECT 1 FROM Canal.Canal WHERE IdCanal=:canal AND Estado='A'")
_TAMANO_PAGINA = 40
_PRODUCTOS_CANAL = text("""
    SELECT TOP (:limite) s.IdSubProducto AS id_sub_producto,
           p.NombreProducto AS producto, s.NombreSubProducto AS subproducto,
           CAST(CASE WHEN EXISTS (
               SELECT 1 FROM ProductosFinancieros.ProductoCanalCupo c
               WHERE c.IdEntidad=s.IdEntidad AND c.IdSubProducto=s.IdSubProducto
                 AND c.IdCanal=:canal AND c.EstadoCupo='A' AND c.VigenciaDesde<=:fecha
                 AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha)
           ) THEN 1 ELSE 0 END AS bit) AS cupo_vigente
    FROM ProductosFinancieros.SubProducto s
    JOIN ProductosFinancieros.Producto p
      ON p.IdEntidad=s.IdEntidad AND p.IdProducto=s.IdProducto
    WHERE s.IdEntidad=:entidad AND s.IdSubProducto>:despues
      AND s.Estado='A' AND p.Estado='A' AND p.TipoProducto IN ('Cuenta','Tarjeta')
    ORDER BY s.IdSubProducto
""")
_LISTAR = text("""
    SELECT DiaISO AS dia_iso, AbreMinuto AS abre_minuto, CierraMinuto AS cierra_minuto
    FROM Canal.HorarioAtencion
    WHERE IdEntidad=:entidad AND IdCanal=:canal ORDER BY DiaISO
""")
_ANTERIOR = text("""
    SELECT DiaISO AS dia_iso, AbreMinuto AS abre_minuto, CierraMinuto AS cierra_minuto
    FROM Canal.HorarioAtencion WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCanal=:canal AND DiaISO=:dia_iso
""")
_INSERTAR = text("""
    INSERT Canal.HorarioAtencion (IdEntidad,IdCanal,DiaISO,AbreMinuto,CierraMinuto)
    VALUES (:entidad,:canal,:dia_iso,:abre_minuto,:cierra_minuto)
""")
_ACTUALIZAR = text("""
    UPDATE Canal.HorarioAtencion SET AbreMinuto=:abre_minuto,CierraMinuto=:cierra_minuto
    WHERE IdEntidad=:entidad AND IdCanal=:canal AND DiaISO=:dia_iso
""")


def _entidad_sesion() -> int:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return entidad.id


def _exigir_canal(conn: Connection, id_canal: int) -> None:
    if conn.execute(_CANAL, {"canal": id_canal}).scalar() is None:
        raise problema(404, "CANAL_NO_ENCONTRADO", "El canal no está disponible.")


@router.get(
    "/productos",
    dependencies=[Depends(solo_parametros("despues"))],
    openapi_extra={"x-permissions": ["prd-consultar"]},
)
def productos_del_canal(
    id_canal: Canal,
    _: LectorProductos,
    conn: Db,
    response: Response,
    despues: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> ProductosCanal:
    entidad = _entidad_sesion()
    _exigir_canal(conn, id_canal)
    fecha = hoy()
    filas = (
        conn.execute(
            _PRODUCTOS_CANAL,
            {
                "entidad": entidad,
                "canal": id_canal,
                "fecha": fecha,
                "despues": despues,
                "limite": _TAMANO_PAGINA + 1,
            },
        )
        .mappings()
        .all()
    )
    subproductos = [SubproductoCanal.model_validate(f) for f in filas[:_TAMANO_PAGINA]]
    response.headers["Cache-Control"] = "no-store"
    siguiente = (
        subproductos[-1].id_sub_producto if len(filas) > _TAMANO_PAGINA else None
    )
    return ProductosCanal(fecha=fecha, subproductos=subproductos, siguiente=siguiente)


@router.get(
    "/operaciones",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": list(ROLES_LECTURA)},
)
def operaciones_del_canal(
    id_canal: Canal, _: Lector, conn: Db, response: Response
) -> list[OperacionCanal]:
    """Consulta las operaciones del catálogo común para un canal vigente."""
    _entidad_sesion()
    _exigir_canal(conn, id_canal)
    filas = conn.execute(_OPERACIONES, {"canal": id_canal}).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [OperacionCanal.model_validate(fila) for fila in filas]


@router.get("/horario", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def listar(
    id_canal: Canal, _: Lector, conn: Db, response: Response
) -> list[DiaHorario]:
    entidad = _entidad_sesion()
    _exigir_canal(conn, id_canal)
    filas = conn.execute(_LISTAR, {"entidad": entidad, "canal": id_canal}).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [DiaHorario.model_validate(fila) for fila in filas]


@router.put("/horario/{dia}", openapi_extra={"x-roles": ["ADMIN"]})
def guardar(
    id_canal: Canal,
    dia: Annotated[int, Path(ge=1, le=7)],
    intervalo: Intervalo,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> DiaHorario:
    horario = DiaHorario(dia_iso=dia, **intervalo.model_dump())
    parametros = {
        "entidad": _entidad_sesion(),
        "canal": id_canal,
        **horario.model_dump(),
    }
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Configuración del horario de atención",
            f"{id_canal}/{dia}",
            solo_fallos=True,
        ) as auditado,
        conn.begin(),
    ):
        _exigir_canal(conn, id_canal)
        fila = conn.execute(_ANTERIOR, parametros).mappings().one_or_none()
        anterior = DiaHorario.model_validate(fila) if fila is not None else None
        if anterior != horario:
            conn.execute(_INSERTAR if anterior is None else _ACTUALIZAR, parametros)
            auditado.confirmar(
                conn,
                cambios={
                    "antes": anterior.model_dump(mode="json", by_alias=True)
                    if anterior
                    else None,
                    "despues": horario.model_dump(mode="json", by_alias=True),
                },
            )
    return horario
