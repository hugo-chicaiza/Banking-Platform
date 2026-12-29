"""Series de tasas e índices: alta, carga de valores e historial (PAR-I03, #867).

Las tablas solo admiten altas. Corregir el valor de una fecha agrega otra revisión de esa
misma fecha y vale la más alta; las anteriores quedan como historial. Por eso la carga
rechaza una fecha futura (no se podría retirar) y no pisa un valor sin que se pida.
"""

import json
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.api.schemas import ValidarDecimal
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.parametros.schemas import Entrada

_SERIE = "Parametros.SerieIndice"
_VALOR = "Parametros.SerieIndiceValor"
_EVENTO = "PAR_VALOR_REGISTRADO"
# Un año diario cabe en una carga; el tope acota la transacción y el evento
_LEER_SERIE = text(
    "SELECT IdSerie AS id_serie, Unidad AS unidad "
    "FROM Parametros.SerieIndice WHERE Codigo = :codigo"
)
_BLOQUEAR_SERIE = text(
    "SELECT IdSerie AS id_serie, Unidad AS unidad "
    "FROM Parametros.SerieIndice WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = :codigo"
)

MAX_VALORES = 400
FECHA_MINIMA = date(1900, 1, 1)
_DUPLICADO_BD = ("(2627)", "(2601)")

Unidad = Literal["PORCENTAJE", "INDICE"]
Periodicidad = Literal[
    "DIARIA", "SEMANAL", "MENSUAL", "TRIMESTRAL", "SEMESTRAL", "ANUAL"
]
Codigo = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]{1,30}$")]
ValorIndice = Annotated[Decimal, Field(max_digits=18, decimal_places=8), ValidarDecimal]


class SerieNueva(Entrada):
    codigo: Codigo
    nombre: Annotated[str, Field(min_length=1, max_length=120)]
    unidad: Unidad
    periodicidad: Periodicidad
    fuente: Annotated[str, Field(min_length=1, max_length=200)]


class ValorSerieNuevo(Entrada):
    fecha: date
    valor: ValorIndice


class CargaValores(Entrada):
    """`corregir` confirma que un valor distinto reemplaza al ya registrado."""

    valores: Annotated[
        list[ValorSerieNuevo], Field(min_length=1, max_length=MAX_VALORES)
    ]
    corregir: bool = False


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------


def instaladas(conn: Connection) -> bool:
    """El código puede llegar antes que la migración 202612281800 (PAR-I03)."""
    return (
        conn.execute(
            text("SELECT OBJECT_ID(N'Parametros.SerieIndiceValor', N'U')")
        ).scalar()
        is not None
    )


def _exigir_instaladas(conn: Connection) -> None:
    if not instaladas(conn):
        raise problema(
            503,
            "SERIES_NO_DISPONIBLES",
            "Las series de índices todavía no están habilitadas.",
        )


def listar(conn: Connection) -> list[dict[str, Any]]:
    """Series por nombre, cada una con su último valor."""
    if not instaladas(conn):
        return []
    return [
        dict(f)
        for f in conn.execute(
            text(
                """
                SELECT s.Codigo AS codigo, s.Nombre AS nombre, s.Unidad AS unidad,
                       s.Periodicidad AS periodicidad, s.Fuente AS fuente,
                       u.Fecha AS ultima_fecha, u.Valor AS ultimo_valor
                FROM Parametros.SerieIndice AS s
                OUTER APPLY (
                    SELECT TOP (1) v.Fecha, v.Valor
                    FROM Parametros.SerieIndiceValor AS v
                    WHERE v.IdEntidad = s.IdEntidad AND v.IdSerie = s.IdSerie
                    ORDER BY v.Fecha DESC, v.Revision DESC
                ) AS u
                ORDER BY s.Nombre, s.Codigo
                """
            )
        ).mappings()
    ]


def _serie(conn: Connection, codigo: str, *, bloquear: bool = False) -> dict[str, Any]:
    """Con `bloquear`, las cargas de una misma serie van de una en una."""
    fila = (
        conn.execute(
            _BLOQUEAR_SERIE if bloquear else _LEER_SERIE,
            {"codigo": codigo},
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(404, "SERIE_NO_ENCONTRADA", "La serie no existe.")
    return dict(fila)


def valores(
    conn: Connection,
    codigo: str,
    desde: date | None,
    hasta: date | None,
    *,
    historial: bool,
    pagina: int,
    tamano: int,
) -> tuple[list[dict[str, Any]], int]:
    """Valores de la serie, del más reciente al más antiguo, y el total. Sin
    `historial`, solo el que vale en cada fecha."""
    if desde and hasta and hasta < desde:
        raise problema(
            422, "RANGO_INVALIDO", "La fecha final no puede ser anterior a la inicial."
        )
    _exigir_instaladas(conn)
    filtro = {
        "serie": _serie(conn, codigo)["id_serie"],
        "desde": desde or FECHA_MINIMA,
        "hasta": hasta or date.max,
    }
    total = conn.execute(
        text(
            """
            SELECT CASE WHEN :historial = 1 THEN COUNT(*) ELSE COUNT(DISTINCT Fecha) END
            FROM Parametros.SerieIndiceValor
            WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
            """
        ),
        filtro | {"historial": int(historial)},
    ).scalar_one()
    filas = conn.execute(
        text(
            """
            WITH v AS (
                SELECT Fecha, Valor, Revision, CreadoPor, FechaCreacion,
                       MAX(Revision) OVER (PARTITION BY Fecha) AS Ultima
                FROM Parametros.SerieIndiceValor
                WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
            )
            SELECT Fecha AS fecha, Valor AS valor, Revision AS revision, CreadoPor,
                   FechaCreacion AS fecha_creacion,
                   CAST(CASE WHEN Revision = Ultima THEN 1 ELSE 0 END AS bit) AS vigente
            FROM v
            WHERE :historial = 1 OR Revision = Ultima
            ORDER BY Fecha DESC, Revision DESC
            OFFSET :salto ROWS FETCH NEXT :tamano ROWS ONLY
            """
        ),
        filtro
        | {
            "historial": int(historial),
            "salto": (pagina - 1) * tamano,
            "tamano": tamano,
        },
    ).mappings()
    return [dict(f) for f in filas], total


# ---------------------------------------------------------------------------
# Altas
# ---------------------------------------------------------------------------


def _error_bd(exc: DBAPIError) -> Exception:
    if any(numero in str(exc.orig) for numero in _DUPLICADO_BD):
        return problema(409, "SERIE_DUPLICADA", "Ya hay una serie con ese código.")
    return traducir_error_bd(exc)


def crear(conn: Connection, usuario: Usuario, ip: str, nueva: SerieNueva) -> None:
    datos = nueva.model_dump()
    with auditar(
        _EVENTO, _SERIE, usuario, ip, "accion=alta_serie", nueva.codigo
    ) as registro:
        try:
            with conn.begin():
                _exigir_instaladas(conn)
                conn.execute(
                    text(
                        """
                        INSERT Parametros.SerieIndice
                            (Codigo, Nombre, Unidad, Periodicidad, Fuente, CreadoPor)
                        VALUES (:codigo, :nombre, :unidad, :periodicidad, :fuente, :actor)
                        """
                    ),
                    datos | {"actor": usuario.id_usuario},
                )
                registro.confirmar(conn, cambios={"antes": None, "despues": datos})
        except DBAPIError as exc:
            raise _error_bd(exc) from None


def _validar(unidad: str, carga: CargaValores, hoy: date) -> None:
    repetidas = Counter(v.fecha for v in carga.valores)
    if len(repetidas) != len(carga.valores):
        raise problema(
            422, "FECHA_REPETIDA", "La carga trae más de un valor para la misma fecha."
        )
    if min(repetidas) < FECHA_MINIMA or max(repetidas) > hoy:
        raise problema(
            422, "FECHA_FUERA_DE_RANGO", "Las fechas van desde 1900 hasta hoy."
        )
    if unidad == "INDICE" and any(v.valor <= 0 for v in carga.valores):
        raise problema(422, "INDICE_NO_POSITIVO", "Un índice es mayor que cero.")


def _actuales(
    conn: Connection, id_serie: int, desde: date, hasta: date
) -> dict[date, tuple[int, Decimal]]:
    """Última revisión de cada fecha del rango."""
    return {
        f["Fecha"]: (f["Revision"], f["Valor"])
        for f in conn.execute(
            text(
                """
                SELECT Fecha, Revision, Valor FROM Parametros.SerieIndiceValor
                WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
                ORDER BY Fecha, Revision
                """
            ),
            {"serie": id_serie, "desde": desde, "hasta": hasta},
        ).mappings()
    }


def cargar(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    codigo: str,
    carga: CargaValores,
    hoy: date,
) -> dict[str, int]:
    """Registra todos los valores o ninguno. Repetir una carga no cambia nada."""
    with auditar(
        _EVENTO, _VALOR, usuario, ip, "accion=carga_valores", codigo
    ) as registro:
        try:
            with conn.begin():
                _exigir_instaladas(conn)
                serie = _serie(conn, codigo, bloquear=True)
                _validar(serie["unidad"], carga, hoy)
                fechas = [v.fecha for v in carga.valores]
                actuales = _actuales(conn, serie["id_serie"], min(fechas), max(fechas))
                nuevos = [
                    v
                    for v in sorted(carga.valores, key=lambda v: v.fecha)
                    if v.fecha not in actuales or actuales[v.fecha][1] != v.valor
                ]
                corregidos = [v for v in nuevos if v.fecha in actuales]
                if corregidos and not carga.corregir:
                    raise problema(
                        409,
                        "VALOR_YA_REGISTRADO",
                        "Una de esas fechas ya tiene otro valor.",
                    )
                if nuevos:
                    _insertar(conn, serie["id_serie"], nuevos, actuales, usuario)
                    registro.confirmar(conn, cambios=_cambios(nuevos, actuales))
        except DBAPIError as exc:
            raise traducir_error_bd(exc) from None
    return {
        "registrados": len(nuevos) - len(corregidos),
        "corregidos": len(corregidos),
        "sin_cambios": len(carga.valores) - len(nuevos),
    }


def _insertar(
    conn: Connection,
    id_serie: int,
    nuevos: list[ValorSerieNuevo],
    actuales: dict[date, tuple[int, Decimal]],
    usuario: Usuario,
) -> None:
    conn.execute(
        text(
            """
            INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Revision, Valor, CreadoPor)
            SELECT :serie, f.Fecha, f.Revision, f.Valor, :actor
            FROM OPENJSON(:filas) WITH (
                Fecha date '$.fecha', Revision smallint '$.revision',
                Valor decimal(18,8) '$.valor'
            ) AS f
            """
        ),
        {
            "serie": id_serie,
            "actor": usuario.id_usuario,
            "filas": json.dumps(
                [
                    {
                        "fecha": v.fecha.isoformat(),
                        "revision": actuales[v.fecha][0] + 1
                        if v.fecha in actuales
                        else 1,
                        "valor": f"{v.valor:f}",
                    }
                    for v in nuevos
                ]
            ),
        },
    )


def _cambios(
    nuevos: list[ValorSerieNuevo], actuales: dict[date, tuple[int, Decimal]]
) -> dict[str, Any]:
    return {
        "antes": {
            v.fecha.isoformat(): f"{actuales[v.fecha][1]:f}"
            for v in nuevos
            if v.fecha in actuales
        },
        "despues": {v.fecha.isoformat(): f"{v.valor:f}" for v in nuevos},
    }
