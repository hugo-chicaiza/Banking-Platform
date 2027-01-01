"""Procedimientos, funciones y vistas invocados como la cooperativa A con ids de B (#993).

Cada objeto de las dos bases se invoca dos veces con los mismos argumentos: como B, de
control, y como A. Los ids salen de filas de B. Todo se deshace. Falla si A cambia filas
de B o recibe datos que solo B tiene. La parte de `scripts.probar_criterios_ais`.
No imprime datos: solo nombres de objetos, números de error y conteos.
"""

import re
import uuid
from decimal import Decimal
from functools import cache
from typing import Any

from sqlalchemy import column, select, table, text

from app.core.database import entidad
from app.core.database.db import get_engine
from app.modules.parametros.service import hoy
from scripts.probar_fuga_api import (
    _COLUMNAS,
    BASES,
    A,
    B,
    _en,
    huellas_en,
    muestra,
    trae_marca,
)

_OBJETOS = text(
    """SELECT s.name, o.name, RTRIM(o.type), p.name, TYPE_NAME(p.user_type_id),
              p.max_length, p.precision, p.scale, p.is_output
       FROM sys.objects o
       JOIN sys.schemas s ON s.schema_id = o.schema_id
       LEFT JOIN sys.parameters p ON p.object_id = o.object_id AND p.parameter_id > 0
       WHERE o.type IN ('P', 'FN', 'IF', 'TF', 'V') AND o.is_ms_shipped = 0
       ORDER BY s.name, o.name, p.parameter_id"""
)
# Parámetros cuyo nombre no es el de la columna que identifican
_COLUMNA = {
    "a": "usuarioid",
    "p": "usuarioid",
    "actor": "usuarioid",
    "autorizadopor": "usuarioid",
    "cerradopor": "usuarioid",
    "creadopor": "usuarioid",
    "evaluadopor": "usuarioid",
    "realizadopor": "usuarioid",
    "alcance": "idsubproducto",
    "asiento": "idasientocontable",
    "cuenta": "idcuentacontable",
    "codigotipo": "codigotipotransaccion",
    "tipotransaccion": "codigotipotransaccion",
    "id": "idsolicitud",
    "solicitud": "idsolicitud",
    "idbovedadestino": "idboveda",
    "idclientepresentante": "idcliente",
    "idagencialimite": "idagencia",
    "plan": "idplan",
}
_FIJOS: dict[str, Any] = {
    "aplicar": 1,
    "aplicarlimiteinstitucional": 0,
    "bloquear": 0,
    "clase": "tasas",
    "gruposlimite": None,
    "lado": "DEBITO",
    "monto": Decimal("1.00"),
    "montoaperturaaplicado": Decimal("0.00"),
    "rolcuenta": None,
    "tipomovimiento": "C",
    "seriesjson": '["AA00000001"]',
    "cantidaddeclarada": 1,
}
# Sin fila de B que señalar
_SIN_FILA = 2_000_000_000
# (error como A, error como B): A no encuentra la fila y B pasa de esa comprobación
_PARES = {
    ("51401", "51402"),
    ("51203", "51206"),
    ("55101", "55102"),
    ("52202", "2627"),
    # usp_AbrirCuenta: A no halla el subproducto de B; B llega al número repetido
    ("57611", "2627"),
}
# La llamada no llegó a ejecutarse como debía: argumentos mal armados
_DEL_ARNES = ("102", "137", "201", "206", "220", "245", "257", "8114", "8115", "8144")


def _tipo(tipo: str, largo: int, precision: int, escala: int) -> str:
    if tipo in ("varchar", "char", "varbinary", "binary", "nvarchar", "nchar"):
        if largo == -1:
            return f"{tipo}(max)"
        return f"{tipo}({largo // 2 if tipo.startswith('n') else largo})"
    if tipo in ("decimal", "numeric"):
        return f"{tipo}({precision},{escala})"
    return tipo


def _es_uuid(valor: Any) -> bool:
    try:
        uuid.UUID(str(valor))
    except ValueError:
        return False
    return True


def _argumento(nombre: str, tipo: str, fijos: dict[str, Any]) -> Any:
    """Un valor del tipo del parámetro; de una fila de B cuando la hay."""
    if nombre == "identidad":
        return B
    if nombre in fijos:
        return fijos[nombre]
    if tipo in ("date", "datetime", "datetime2", "smalldatetime"):
        return hoy()
    if tipo in ("binary", "varbinary"):
        return bytes(32)
    if tipo in ("decimal", "numeric", "money", "smallmoney", "float", "real"):
        return Decimal("1.00")
    if tipo == "bit":
        return 0
    valor = muestra(_COLUMNA.get(nombre, nombre))
    if tipo in ("bigint", "int", "smallint", "tinyint"):
        if type(valor) is int:
            return valor
        defecto = _SIN_FILA if tipo in ("bigint", "int") else 1
        return {"anio": hoy().year, "mes": hoy().month}.get(nombre, defecto)
    if tipo == "uniqueidentifier":
        return valor if _es_uuid(valor) else str(uuid.uuid4())
    if nombre in ("org", "organizacion"):
        return f"org_ensayo_{B}"
    if isinstance(valor, str):
        return valor
    return "[]" if "json" in nombre or nombre == "contenido" else "AIS993"


@cache
def _valores(nombre: str, de: int) -> frozenset:
    """Los valores de esa columna en las filas de una cooperativa."""
    todos: set = set()
    for base in BASES:
        with _en(de), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            for esquema, tabla, real in conn.execute(
                _COLUMNAS, {"nombre": nombre}
            ).all():
                filas = table(tabla, column("IdEntidad"), column(real), schema=esquema)
                todos.update(
                    conn.execute(
                        select(filas.c[real]).distinct().where(filas.c.IdEntidad == de)
                    ).scalars()
                )
    return frozenset(todos)


def _solo_de_b(columna: str, valor: Any) -> bool:
    """El valor está en esa columna en filas de B y en ninguna de A."""
    nombre = columna.replace("_", "").lower()
    if not nombre.startswith("id") or nombre == "identidad" or type(valor) is not int:
        return False
    return valor in _valores(nombre, B) and valor not in _valores(nombre, A)


def _llamada(esquema: str, objeto: str, clase: str, parametros: list) -> str:
    nombre = f"[{esquema}].[{objeto}]"
    if clase == "V":
        return f"SELECT * FROM {nombre}"  # nosec B608
    marcas = ",".join("?" for _ in parametros)
    if clase == "FN":
        return f"SELECT {nombre}({marcas}) AS [{objeto}]"  # nosec B608
    if clase in ("IF", "TF"):
        return f"SELECT * FROM {nombre}({marcas})"  # nosec B608
    declarar, argumentos, salidas = [], [], []
    for i, p in enumerate(parametros):
        if p["salida"]:
            declarar.append(f"DECLARE @s{i} {p['tipo']};")
            argumentos.append(f"{p['nombre']}=@s{i} OUTPUT")
            salidas.append(f"@s{i} AS [{p['nombre'][1:]}]")
        else:
            argumentos.append(f"{p['nombre']}=?")
    final = f"; SELECT {','.join(salidas)}" if salidas else ""
    return (
        f"SET NOCOUNT ON; {' '.join(declarar)} EXEC {nombre} "
        f"{','.join(argumentos)}{final}"
    )


def _ejecutar(base: str, como: int, sql: str, valores: list) -> dict[str, Any]:
    """Invoca dentro de una transacción que se deshace; antes de deshacer mira, con la
    misma conexión, las filas de cada cooperativa. Solo el rechazo de la llamada es un
    resultado: si falla la foto, se propaga."""
    resultado: dict[str, Any] = {"error": None, "filas": [], "cambia": {}}
    with _en(como), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
        transaccion = conn.begin()

        def mirar() -> dict[int, dict]:
            fotos = {}
            for de in (A, B):
                conn.exec_driver_sql(entidad._FIJAR, (de,))
                fotos[de] = huellas_en(conn, de)
            conn.exec_driver_sql(entidad._FIJAR, (como,))
            return fotos

        try:
            antes = mirar()
            try:
                cursor = conn.connection.cursor()
                try:
                    cursor.execute(sql, *valores)
                    while True:
                        if cursor.description:
                            columnas = [c[0] for c in cursor.description]
                            resultado["filas"] += [
                                dict(zip(columnas, fila, strict=True))
                                for fila in cursor.fetchall()
                            ]
                        if not cursor.nextset():
                            break
                finally:
                    cursor.close()
            except Exception as exc:  # noqa: BLE001 - el rechazo es un resultado
                numero = re.search(r"\((\d{3,6})\)", str(getattr(exc, "orig", exc)))
                resultado["error"] = numero[1] if numero else type(exc).__name__
            else:
                despues = mirar()
                resultado["cambia"] = {
                    de: sorted(
                        t for t, h in despues[de].items() if antes[de].get(t) != h
                    )
                    for de in (A, B)
                }
        finally:
            transaccion.rollback()
    return resultado


def _foto(base: str) -> dict:
    """Las filas de B ya confirmadas."""
    with _en(B), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
        return huellas_en(conn, B)


def _con_datos(resultado: dict[str, Any]) -> bool:
    return any(
        v not in (None, 0, False) for f in resultado["filas"] for v in f.values()
    )


def _resumen(resultado: dict[str, Any]) -> str:
    if resultado["error"]:
        return f"error {resultado['error']}"
    cambia = sum(len(t) for t in resultado["cambia"].values())
    return f"{len(resultado['filas'])} filas, {cambia} tablas cambiadas"


def invocar(informe: Any, cuenta_b: int, transaccion_b: int) -> None:
    """#993: cada procedimiento, función y vista, como A con ids de B."""
    fijos = _FIJOS | {"idcuenta": cuenta_b, "idtransaccion": transaccion_b}
    total = demostrados = 0
    for base in BASES:
        with _en(A), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            objetos: dict[tuple[str, str, str], list] = {}
            for esquema, objeto, clase, nombre, tipo, *medidas, salida in conn.execute(
                _OBJETOS
            ):
                lista = objetos.setdefault((esquema, objeto, clase), [])
                if nombre:
                    lista.append(
                        {
                            "nombre": nombre,
                            "base": tipo,
                            "tipo": _tipo(tipo, *medidas),
                            "salida": salida,
                        }
                    )
        for (esquema, objeto, clase), parametros in objetos.items():
            total += 1
            quien = f"{base} {esquema}.{objeto}"
            try:
                entradas = [p for p in parametros if not p["salida"]]
                nombres = [p["nombre"][1:].replace("_", "").lower() for p in entradas]
                valores = [
                    _argumento(n, p["base"], fijos)
                    for n, p in zip(nombres, entradas, strict=True)
                ]
                if "desglosejson" in nombres:
                    denominacion = muestra("iddenominacion") or _SIN_FILA
                    valores[nombres.index("desglosejson")] = (
                        f'[{{"IdDenominacion":{int(denominacion)},"Cantidad":1}}]'
                    )
                # Una vista no recibe ids: el control es lo que B ve y A no
                ajeno = clase == "V" or any(
                    n == "identidad"
                    or (
                        (columna := _COLUMNA.get(n, n)) is not None
                        and _solo_de_b(columna, v)
                    )
                    for n, v in zip(nombres, valores, strict=True)
                )
                sql = _llamada(esquema, objeto, clase, parametros)
                antes = _foto(base)
                control = _ejecutar(base, B, sql, valores)
                ataque = _ejecutar(base, A, sql, valores)
                sin_deshacer = _foto(base) != antes
            except Exception as exc:  # noqa: BLE001 - que sigan los demás objetos
                informe.fallo(993, f"{quien} sin invocar: {type(exc).__name__}")
                continue
            if sin_deshacer:
                informe.fallo(
                    993, f"{quien}: las filas de B no volvieron a como estaban"
                )
            for como, corrida in (("A", ataque), ("B", control)):
                error = corrida["error"]
                if error and (error in _DEL_ARNES or not error.isdigit()):
                    informe.fallo(993, f"{quien} no se ejecutó como {como}: {error}")
            if tablas := ataque["cambia"].get(B):
                informe.fallo(993, f"{quien} de A cambió {', '.join(tablas[:10])} de B")
            filas = ataque["filas"]
            if (
                trae_marca(repr(filas).encode())
                or any(f.get("IdEntidad") == B for f in filas)
                or any(
                    _solo_de_b("idfechacontable" if c == "fn_IdFechaContable" else c, v)
                    for f in filas
                    for c, v in f.items()
                )
            ):
                informe.fallo(993, f"{quien} entrega a A datos de B")
            # El control vale si con esos ids B obtiene algo que A no
            vale = (ataque["error"], control["error"]) in _PARES or (
                ajeno
                and not control["error"]
                and (control["cambia"].get(B) or _con_datos(control))
                and (
                    ataque["error"]
                    or not _con_datos(ataque)
                    or filas != control["filas"]
                )
            )
            demostrados += bool(vale)
            propias = ataque["cambia"].get(A)
            informe.ok(
                993,
                f"{quien}: A {_resumen(ataque)}; control B {_resumen(control)}; "
                f"{'con' if vale else 'sin'} control"
                f"{'' if ajeno else ', sin id exclusivo de B'}"
                f"{f', A escribe en {chr(32).join(propias[:5])}' if propias else ''}",
            )
    informe.ok(
        993,
        f"{total} procedimientos, funciones y vistas invocados como A; {demostrados} con un "
        "control de B que prueba que los ids servían",
    )
