"""Series de tasas e índices: alta, carga de valores e historial (PAR-I03, #867).

Las tablas solo admiten altas. Corregir el valor de una fecha agrega otra revisión de esa
misma fecha y vale la más alta; las anteriores quedan como historial. Por eso la carga
rechaza una fecha futura (no se podría retirar) y no pisa un valor sin que se pida.

Una serie oficial (Banco Central, Superintendencia) es común a todas las cooperativas y la
mantiene un administrador de plataforma (#865); cada una conserva además las suyas. Un
código es de una oficial o de una propia, nunca de las dos.
"""

import json
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import Field, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.api.schemas import ValidarDecimal
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.core.security.plataforma import exigir_administrador_plataforma
from app.modules.parametros import comunes
from app.modules.parametros.schemas import Entrada
from app.modules.parametros.series_sql import OFICIALES, PROPIAS, Consultas

_EVENTO = "PAR_VALOR_REGISTRADO"
# Un año diario cabe en una carga; el tope acota la transacción y el evento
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
    # Común a todas las cooperativas: solo la crea un administrador de plataforma
    oficial: bool = False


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


def _hay_oficiales(conn: Connection) -> bool:
    """Las oficiales llegan con la migración 202612292000 (#865)."""
    return (
        conn.execute(
            text("SELECT OBJECT_ID(N'Parametros.SerieOficialValor', N'U')")
        ).scalar()
        is not None
    )


def _no_disponibles() -> HTTPException:
    return problema(
        503,
        "SERIES_NO_DISPONIBLES",
        "Las series de índices todavía no están habilitadas.",
    )


def _exigir_instaladas(conn: Connection) -> None:
    if not instaladas(conn):
        raise _no_disponibles()


def _por_nombre(serie: dict[str, Any]) -> tuple[str, str]:
    """Orden alfabético con «Índice» entre las de la i."""
    return unicodedata.normalize("NFD", serie["nombre"]).casefold(), serie["codigo"]


def listar(conn: Connection) -> list[dict[str, Any]]:
    """Series propias y oficiales por nombre, cada una con su último valor."""
    if not instaladas(conn):
        return []
    return sorted(
        (
            {**f, "oficial": consultas is OFICIALES}
            for consultas in _tablas(conn)
            for f in conn.execute(consultas.listar).mappings()
        ),
        key=_por_nombre,
    )


def _tablas(conn: Connection) -> tuple[Consultas, ...]:
    return (PROPIAS, OFICIALES) if _hay_oficiales(conn) else (PROPIAS,)


def _serie(
    conn: Connection, codigo: str, *, bloquear: bool = False
) -> tuple[Consultas, dict[str, Any]]:
    """La serie y sus tablas. Con `bloquear`, sus cargas van de una en una."""
    for consultas in _tablas(conn):
        fila = (
            conn.execute(
                consultas.bloquear if bloquear else consultas.leer, {"codigo": codigo}
            )
            .mappings()
            .first()
        )
        if fila is not None:
            return consultas, dict(fila)
    raise problema(404, "SERIE_NO_ENCONTRADA", "La serie no existe.")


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
    consultas, serie = _serie(conn, codigo)
    filtro = {
        "serie": serie["id_serie"],
        "desde": desde or FECHA_MINIMA,
        "hasta": hasta or date.max,
    }
    total = conn.execute(
        consultas.contar, filtro | {"historial": int(historial)}
    ).scalar_one()
    filas = conn.execute(
        consultas.pagina,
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


def _duplicada() -> HTTPException:
    return problema(409, "SERIE_DUPLICADA", "Ya hay una serie con ese código.")


def _error_bd(exc: DBAPIError) -> Exception:
    if any(numero in str(exc.orig) for numero in _DUPLICADO_BD):
        return _duplicada()
    return traducir_error_bd(exc)


def _exigir_libre(conn: Connection, consultas: Consultas, codigo: str) -> None:
    """Con el código bloqueado hasta el fin de la transacción."""
    if conn.execute(consultas.bloquear, {"codigo": codigo}).first() is not None:
        raise _duplicada()


def crear(conn: Connection, usuario: Usuario, ip: str, nueva: SerieNueva) -> None:
    datos = nueva.model_dump()
    consultas = OFICIALES if nueva.oficial else PROPIAS
    with auditar(
        _EVENTO, consultas.tabla, usuario, ip, "accion=alta_serie", nueva.codigo
    ) as registro:
        if nueva.oficial:
            exigir_administrador_plataforma(usuario.interno())
        try:
            with comunes.transaccion(conn):
                _exigir_instaladas(conn)
                hay_oficiales = _hay_oficiales(conn)
                if nueva.oficial and not hay_oficiales:
                    raise _no_disponibles()
                if hay_oficiales and not nueva.oficial:
                    _exigir_libre(conn, OFICIALES, nueva.codigo)
                conn.execute(consultas.crear, datos | {"actor": usuario.id_usuario})
                if nueva.oficial:
                    comunes.en_cada_cooperativa(
                        conn, lambda _: _exigir_libre(conn, PROPIAS, nueva.codigo)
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
    conn: Connection, consultas: Consultas, id_serie: int, desde: date, hasta: date
) -> dict[date, tuple[int, Decimal]]:
    """Última revisión de cada fecha del rango."""
    return {
        f["Fecha"]: (f["Revision"], f["Valor"])
        for f in conn.execute(
            consultas.actuales,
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
        _EVENTO, PROPIAS.tabla_valor, usuario, ip, "accion=carga_valores", codigo
    ) as registro:
        with conn.begin():
            _exigir_instaladas(conn)
            oficial = _serie(conn, codigo)[0] is OFICIALES
        if oficial:
            registro.detalle = "serie=oficial"
            exigir_administrador_plataforma(usuario.interno())
        try:
            with conn.begin():
                consultas, serie = _serie(conn, codigo, bloquear=True)
                _validar(serie["unidad"], carga, hoy)
                fechas = [v.fecha for v in carga.valores]
                actuales = _actuales(
                    conn, consultas, serie["id_serie"], min(fechas), max(fechas)
                )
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
                    _insertar(
                        conn, consultas, serie["id_serie"], nuevos, actuales, usuario
                    )
                    registro.confirmar(
                        conn,
                        cambios=_cambios(nuevos, actuales),
                        objetivo=consultas.tabla_valor,
                    )
        except DBAPIError as exc:
            raise traducir_error_bd(exc) from None
    return {
        "registrados": len(nuevos) - len(corregidos),
        "corregidos": len(corregidos),
        "sin_cambios": len(carga.valores) - len(nuevos),
    }


def _insertar(
    conn: Connection,
    consultas: Consultas,
    id_serie: int,
    nuevos: list[ValorSerieNuevo],
    actuales: dict[date, tuple[int, Decimal]],
    usuario: Usuario,
) -> None:
    conn.execute(
        consultas.cargar,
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
