"""PAR-006 · Actividades permitidas por tipo de oficina.

Un tipo de oficina sin filas no está configurado y admite todo. Con al menos una fila,
solo se admite lo que la matriz permite; la fila de un producto manda sobre la general.
La comprobación la llama el servicio que mueve dinero, nunca la pantalla.
"""

from collections.abc import Callable
from datetime import date

from sqlalchemy import Connection, column, delete, insert, select, table, text

from app.core.api.errors import problema
from app.modules.organizacion import autorizaciones

_AGENCIA = table(
    "Agencia",
    column("IdAgencia"),
    column("Codigo"),
    column("TipoAgencia"),
    schema="Organizacion",
)
_MATRIZ = table(
    "ActividadOficina",
    column("TipoAgencia"),
    column("CodigoTransaccion"),
    column("IdProducto"),
    column("Permitida"),
    column("ModificadoPor"),
    schema="Organizacion",
)
_SUBPRODUCTO = table(
    "SubProducto",
    column("IdSubProducto"),
    column("IdProducto"),
    schema="ProductosFinancieros",
)
_CUENTA = table("Cuenta", column("IdCuenta"), column("IdSubProducto"), schema="Cuentas")
_CREDITO = table(
    "Credito", column("IdCredito"), column("IdSubProducto"), schema="Credito"
)


_SALIDA_INTERBANCARIA = text("""
    SELECT DISTINCT v.CodigoTipo FROM (
        SELECT CodigoTipo, ROW_NUMBER() OVER(
            PARTITION BY IdAgencia ORDER BY VigenciaDesde DESC) AS orden
        FROM Transacciones.InterbancariaConfiguracion
        WHERE IdOrganizacion=:org AND Hito='I01' AND VigenciaDesde<=:fecha
    ) AS v WHERE v.orden=1 ORDER BY v.CodigoTipo
""")


def subproducto_de_cuenta(conn: Connection, id_cuenta: int) -> int | None:
    return conn.execute(
        select(_CUENTA.c.IdSubProducto).where(_CUENTA.c.IdCuenta == id_cuenta)
    ).scalar_one_or_none()


def subproducto_de_credito(conn: Connection, id_credito: int) -> int | None:
    return conn.execute(
        select(_CREDITO.c.IdSubProducto).where(_CREDITO.c.IdCredito == id_credito)
    ).scalar_one_or_none()


def _reglas(conn: Connection, id_agencia: str, transaccion: str) -> list[dict]:
    """Filas de la matriz del tipo de la oficina; vacío si el tipo no está configurado.

    Cada fila trae la oficina; las de otra transacción solo marcan que el tipo está
    configurado. HOLDLOCK: un cambio de la matriz espera a la operación en curso.
    """
    consulta = (
        select(
            _AGENCIA.c.Codigo,
            _AGENCIA.c.TipoAgencia,
            _MATRIZ.c.CodigoTransaccion,
            _MATRIZ.c.IdProducto,
            _MATRIZ.c.Permitida,
        )
        .select_from(
            _AGENCIA.join(_MATRIZ, _MATRIZ.c.TipoAgencia == _AGENCIA.c.TipoAgencia)
        )
        .where(_AGENCIA.c.IdAgencia == id_agencia)
        .with_hint(_MATRIZ, "WITH (HOLDLOCK)", dialect_name="mssql")
    )
    return [dict(f) for f in conn.execute(consulta).mappings()]


def _producto(conn: Connection, id_subproducto: int | None) -> int | None:
    if id_subproducto is None:
        return None
    return conn.execute(
        select(_SUBPRODUCTO.c.IdProducto).where(
            _SUBPRODUCTO.c.IdSubProducto == id_subproducto
        )
    ).scalar_one_or_none()


def verificar(
    conn: Connection,
    id_agencia: str,
    transaccion: str,
    id_subproducto: Callable[[], int | None],
) -> None:
    """409 OPERACION_NO_AUTORIZADA o ACTIVIDAD_NO_PERMITIDA_EN_OFICINA con el motivo."""
    autorizaciones.exigir(conn, transaccion)
    reglas = _reglas(conn, id_agencia, transaccion)
    if not reglas:
        return
    propias = [r for r in reglas if r["CodigoTransaccion"] == transaccion]
    producto = None
    if any(r["IdProducto"] is not None for r in propias):
        producto = _producto(conn, id_subproducto())
    regla = next(
        (r for r in propias if producto is not None and r["IdProducto"] == producto),
        next((r for r in propias if r["IdProducto"] is None), None),
    )
    if regla is not None and regla["Permitida"]:
        return
    oficina = f"{reglas[0]['Codigo']} ({reglas[0]['TipoAgencia']})"
    raise problema(
        409,
        "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA",
        f"La oficina {oficina} no tiene permitida la transacción {transaccion}.",
    )


def transferencias_interbancarias(
    conn: Connection, organizacion: str, fecha: date
) -> list[str]:
    """Códigos de salida (hito I01) vigentes en alguna agencia de la institución."""
    return list(
        conn.execute(
            _SALIDA_INTERBANCARIA, {"org": organizacion, "fecha": fecha}
        ).scalars()
    )


def listar(conn: Connection, tipo_agencia: str | None) -> list[dict]:
    consulta = select(
        _MATRIZ.c.TipoAgencia.label("tipo_agencia"),
        _MATRIZ.c.CodigoTransaccion.label("codigo_transaccion"),
        _MATRIZ.c.IdProducto.label("id_producto"),
        _MATRIZ.c.Permitida.label("permitida"),
    ).order_by(_MATRIZ.c.TipoAgencia, _MATRIZ.c.CodigoTransaccion, _MATRIZ.c.IdProducto)
    if tipo_agencia is not None:
        consulta = consulta.where(_MATRIZ.c.TipoAgencia == tipo_agencia)
    return [dict(f) for f in conn.execute(consulta).mappings()]


def reemplazar(
    conn: Connection, tipo_agencia: str, filas: list[dict], usuario: int
) -> None:
    """Sustituye la matriz completa del tipo en la transacción del llamador."""
    conn.execute(delete(_MATRIZ).where(_MATRIZ.c.TipoAgencia == tipo_agencia))
    conn.execute(
        insert(_MATRIZ),
        [
            {
                "TipoAgencia": tipo_agencia,
                "CodigoTransaccion": f["codigo_transaccion"],
                "IdProducto": f["id_producto"],
                "Permitida": f["permitida"],
                "ModificadoPor": usuario,
            }
            for f in filas
        ],
    )
