"""GOB-I03 · Aportación mínima y antigüedad para productos y cargos (#1028).

Los requisitos son restricciones del subproducto (`ProductoRestriccion`), con su vigencia y
su aprobación. El mínimo para ocupar un cargo es un parámetro de la entidad, también con
vigencia y aprobación; sin valor vigente no se exige.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from fastapi import HTTPException
from sqlalchemy import Connection, Date, DateTime, Numeric, column, func, or_, select
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.entidad import id_actual
from app.modules.clientes.habilitacion import dia_ecuador
from app.modules.parametros import general
from app.modules.productos import repository as repo

APORTE_MINIMO: Final = "APORTE_MINIMO"
ANTIGUEDAD: Final = "ANTIGUEDAD_APORTES_DIAS"
TIPOS: Final = frozenset({APORTE_MINIMO, ANTIGUEDAD})
CERTIFICADOS: Final = "APO001-STD"
MINIMO_CARGOS: Final = "GOB_APORTE_MINIMO_CARGOS"
# Los que se eligen entre socios. El gerente y el secretario pueden no serlo
CARGOS_DE_SOCIOS: Final = frozenset({"Representante", "Vocal"})

_CUENTA = TableClause(
    "Cuenta",
    column("IdEntidad"),
    column("IdCliente"),
    column("IdSubProducto"),
    column("Estado"),
    column("FechaActivacion", DateTime),
    schema="Cuentas",
)
_SUBPRODUCTO = TableClause(
    "SubProducto",
    column("IdEntidad"),
    column("IdSubProducto"),
    column("CodigoSubProducto"),
    column("NombreSubProducto"),
    column("Estado"),
    column("EstadoSubProducto"),
    schema="ProductosFinancieros",
)
_RESTRICCION = TableClause(
    "ProductoRestriccion",
    column("IdEntidad"),
    column("IdSubProducto"),
    column("TipoRestriccion"),
    column("Dias"),
    column("Monto", Numeric(18, 2)),
    column("VigenciaDesde", Date),
    column("VigenciaHasta", Date),
    column("Estado"),
    schema="ProductosFinancieros",
)


class RequisitoFaltante(CamelModel):
    codigo: str
    detalle: str


class ProductoRestringido(CamelModel):
    id_sub_producto: int
    nombre: str
    motivos: list[RequisitoFaltante]


def _aportes(conn: Connection, id_cliente: int) -> tuple[Decimal, date | None]:
    """Aportes del cliente y desde cuándo los tiene."""
    from app.modules.cuentas.aportes_repository import total_aportes_cliente

    desde = conn.execute(
        select(func.min(_CUENTA.c.FechaActivacion))
        .join(_SUBPRODUCTO, _SUBPRODUCTO.c.IdSubProducto == _CUENTA.c.IdSubProducto)
        .where(
            _CUENTA.c.IdEntidad == id_actual(),
            _CUENTA.c.IdCliente == id_cliente,
            _SUBPRODUCTO.c.CodigoSubProducto == CERTIFICADOS,
            _CUENTA.c.Estado.not_in(("Cerrada", "Anulada", "PendienteDeposito")),
        )
    ).scalar()
    return (
        total_aportes_cliente(conn, id_cliente),
        dia_ecuador(desde) if desde is not None else None,
    )


def evaluar(
    total: Decimal,
    desde: date | None,
    fecha: date,
    *,
    minimo: Decimal | None,
    dias: int | None,
) -> list[RequisitoFaltante]:
    motivos = []
    if minimo is not None and total < minimo:
        motivos.append(
            RequisitoFaltante(
                codigo="APORTE_MINIMO_NO_CUMPLIDO",
                detalle=f"Requiere USD {minimo:.2f} en aportes y tiene USD {total:.2f}.",
            )
        )
    if dias is not None and (desde is None or desde + timedelta(days=dias) > fecha):
        cumplidos = max(0, (fecha - desde).days) if desde is not None else 0
        motivos.append(
            RequisitoFaltante(
                codigo="ANTIGUEDAD_NO_CUMPLIDA",
                detalle=f"Requiere {dias} días con aportes y tiene {cumplidos}.",
            )
        )
    return motivos


def faltantes(
    conn: Connection,
    id_cliente: int,
    fecha: date,
    *,
    minimo: Decimal | None,
    dias: int | None,
) -> list[RequisitoFaltante]:
    if minimo is None and dias is None:
        return []
    total, desde = _aportes(conn, id_cliente)
    return evaluar(total, desde, fecha, minimo=minimo, dias=dias)


def _limites(filas: list[dict[str, Any]]) -> tuple[Decimal | None, int | None]:
    montos = [
        Decimal(f["monto"]) for f in filas if f["tipo_restriccion"] == APORTE_MINIMO
    ]
    dias = [int(f["dias"]) for f in filas if f["tipo_restriccion"] == ANTIGUEDAD]
    return max(montos, default=None), max(dias, default=None)


def de_producto(
    conn: Connection, id_cliente: int, id_subproducto: int, fecha: date
) -> list[RequisitoFaltante]:
    """Lo que le falta al cliente para pedir el subproducto."""
    minimo, dias = _limites(
        repo.restricciones_vigentes(conn, id_subproducto, fecha, "ELEGIBILIDAD")
    )
    return faltantes(conn, id_cliente, fecha, minimo=minimo, dias=dias)


def exigir_para_cargo(
    conn: Connection, id_cliente: int, cargo: str, fecha: date
) -> None:
    """422 si el cliente no llega hoy al aporte mínimo del cargo. La antigüedad la
    comprueba cada órgano (GOB-I01)."""
    if cargo not in CARGOS_DE_SOCIOS:
        return
    try:
        minimo = general.valor(conn, MINIMO_CARGOS, fecha)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return
    motivos = faltantes(conn, id_cliente, fecha, minimo=Decimal(str(minimo)), dias=None)
    if motivos:
        raise problema(
            422,
            "REQUISITO_APORTES_NO_CUMPLIDO",
            "El cliente no cumple los aportes que exige el cargo.",
            bloqueos=[m.detalle for m in motivos],
        )


def productos_restringidos(
    conn: Connection, id_cliente: int, fecha: date
) -> list[ProductoRestringido]:
    filas = conn.execute(
        select(
            _RESTRICCION.c.IdSubProducto,
            _SUBPRODUCTO.c.NombreSubProducto,
            _RESTRICCION.c.TipoRestriccion.label("tipo_restriccion"),
            _RESTRICCION.c.Dias.label("dias"),
            _RESTRICCION.c.Monto.label("monto"),
        )
        .join(
            _SUBPRODUCTO, _SUBPRODUCTO.c.IdSubProducto == _RESTRICCION.c.IdSubProducto
        )
        .where(
            _RESTRICCION.c.IdEntidad == id_actual(),
            _RESTRICCION.c.TipoRestriccion.in_(sorted(TIPOS)),
            _RESTRICCION.c.Estado == "A",
            _RESTRICCION.c.VigenciaDesde <= fecha,
            or_(
                _RESTRICCION.c.VigenciaHasta.is_(None),
                _RESTRICCION.c.VigenciaHasta >= fecha,
            ),
            _SUBPRODUCTO.c.Estado == "A",
            _SUBPRODUCTO.c.EstadoSubProducto == "Activo",
            _SUBPRODUCTO.c.CodigoSubProducto != CERTIFICADOS,
        )
        .order_by(_SUBPRODUCTO.c.NombreSubProducto, _RESTRICCION.c.IdSubProducto)
    ).mappings()
    por_producto: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for f in filas:
        por_producto.setdefault(
            (f["IdSubProducto"], f["NombreSubProducto"]), []
        ).append(dict(f))
    if not por_producto:
        return []
    total, desde = _aportes(conn, id_cliente)
    resultado = []
    for (id_, nombre), restricciones in por_producto.items():
        minimo, dias = _limites(restricciones)
        motivos = evaluar(total, desde, fecha, minimo=minimo, dias=dias)
        if motivos:
            resultado.append(
                ProductoRestringido(id_sub_producto=id_, nombre=nombre, motivos=motivos)
            )
    return resultado
