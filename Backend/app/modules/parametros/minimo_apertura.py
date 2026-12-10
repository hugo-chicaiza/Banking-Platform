"""CAJ · Mínimo de apertura (E0-09) frente al máximo de cada caja (LimiteEfectivoCaja).

El mínimo efectivo de una agencia en una fecha es su valor propio vigente o, si no lo
tiene, el institucional: la misma precedencia que ``general.valor``. Ninguna caja activa
con máximo puede quedar con un máximo menor que ese mínimo, ni hoy ni en las vigencias ya
programadas. Quien cambie cualquiera de los dos lados bloquea antes la definición del
parámetro (``general.definicion(..., bloquear=True)``), así los cambios se serializan.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import Connection, text

from app.core.api.errors import problema

CLAVE = "CAJ_MONTO_MINIMO_APERTURA"
_LISTADOS = 20


@dataclass(frozen=True)
class Tramo:
    agencia: str | None
    valor: Decimal
    desde: date
    hasta: date | None

    def cubre(self, fecha: date) -> bool:
        return self.desde <= fecha and (self.hasta is None or fecha <= self.hasta)


@dataclass(frozen=True)
class Maximo:
    id_caja: int
    codigo: str
    agencia: str
    limite: Decimal


@dataclass(frozen=True)
class Conflicto:
    caja: Maximo
    minimo: Decimal
    desde: date


def tramos(conn: Connection, desde: date) -> list[Tramo]:
    """Valores activos del mínimo que siguen vigentes en ``desde`` o empiezan después."""
    filas = conn.execute(
        text("""
        SELECT v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta
        FROM Parametros.ParametroValor v
        JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
        WHERE p.Clave = :clave AND v.Estado = 'A'
          AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= CAST(:desde AS date))
    """),
        {"clave": CLAVE, "desde": desde},
    )
    resultado = []
    for agencia, valor, inicio, fin in filas:
        try:
            monto = Decimal(valor)
        except InvalidOperation:
            continue
        resultado.append(
            Tramo(agencia.strip() if agencia else None, monto, inicio, fin)
        )
    return resultado


def maximos(conn: Connection, id_caja: int | None = None) -> list[Maximo]:
    """Cajas activas con máximo. HOLDLOCK: nadie cambia el máximo leído hasta el commit."""
    filas = conn.execute(
        text("""
        SELECT IdCajaFisica, CodigoCaja, IdAgencia, LimiteEfectivoCaja
        FROM Caja.CajaFisica WITH (HOLDLOCK)
        WHERE Estado = 1 AND LimiteEfectivoCaja IS NOT NULL
          AND (CAST(:id AS int) IS NULL OR IdCajaFisica = CAST(:id AS int))
    """),
        {"id": id_caja},
    )
    return [
        Maximo(int(id_), codigo, agencia.strip(), Decimal(limite))
        for id_, codigo, agencia, limite in filas
    ]


def programado(
    actuales: Iterable[Tramo],
    agencia: str | None,
    valor: Decimal,
    desde: date,
    hasta: date | None = None,
) -> list[Tramo]:
    """El estado que deja ``general.programar``: el tramo que cubre ``desde`` termina antes."""
    corte = desde - timedelta(days=1)
    nuevos = [
        replace(t, hasta=corte)
        if t.agencia == agencia and t.desde < desde and t.cubre(desde)
        else t
        for t in actuales
    ]
    return [*nuevos, Tramo(agencia, valor, desde, hasta)]


def minimo(vigentes: Iterable[Tramo], agencia: str, fecha: date) -> Decimal | None:
    """El valor propio de la agencia prevalece sobre el institucional."""
    candidatos = [t for t in vigentes if t.cubre(fecha)]
    for alcance in (agencia, None):
        propios = [t for t in candidatos if t.agencia == alcance]
        if propios:
            return max(propios, key=lambda t: t.desde).valor
    return None


def conflictos(
    vigentes: list[Tramo], cajas: Iterable[Maximo], hoy: date
) -> list[Conflicto]:
    """Cajas cuyo máximo queda por debajo del mínimo efectivo de su agencia desde ``hoy``."""
    fechas = {hoy}
    for t in vigentes:
        if t.desde > hoy:
            fechas.add(t.desde)
        if t.hasta is not None and hoy <= t.hasta < date.max:
            fechas.add(t.hasta + timedelta(days=1))
    resultado = []
    for caja in sorted(cajas, key=lambda c: (c.agencia, c.codigo)):
        for fecha in sorted(fechas):
            monto = minimo(vigentes, caja.agencia, fecha)
            if monto is not None and monto > caja.limite:
                resultado.append(Conflicto(caja, monto, fecha))
                break
    return resultado


def exigir_compatibles(
    encontrados: list[Conflicto],
    codigo: str = "MINIMO_SUPERA_LIMITE_CAJA",
    mensaje: str = "El monto mínimo de apertura superaría el límite de efectivo de alguna caja.",
) -> None:
    if encontrados:
        raise problema(
            422,
            codigo,
            mensaje,
            bloqueos=[
                f"{c.caja.agencia}/{c.caja.codigo}: máximo {c.caja.limite:.2f}, "
                f"mínimo {c.minimo:.2f} desde {c.desde.isoformat()}"
                for c in encontrados[:_LISTADOS]
            ],
        )


def validar_programacion(
    conn: Connection,
    agencia: str | None,
    valor: Decimal,
    desde: date,
    hasta: date | None,
    hoy: date,
) -> None:
    """Antes de programar un mínimo: el estado resultante debe respetar cada máximo."""
    if not valor > 0:
        raise problema(
            422,
            "VALOR_FUERA_DE_RANGO",
            "El mínimo de apertura debe ser mayor que cero.",
        )
    inicio = min(hoy, desde)
    exigir_compatibles(
        conflictos(
            programado(tramos(conn, inicio), agencia, valor, desde, hasta),
            maximos(conn),
            hoy,
        )
    )


def validar_estado(conn: Connection, hoy: date) -> None:
    """Después de cancelar un valor futuro: el estado guardado debe seguir siendo válido."""
    exigir_compatibles(conflictos(tramos(conn, hoy), maximos(conn), hoy))


def validar_maximo(conn: Connection, caja: Maximo, hoy: date) -> None:
    """Antes de cambiar el máximo de una caja activa."""
    exigir_compatibles(
        conflictos(tramos(conn, hoy), [caja], hoy),
        "LIMITE_INFERIOR_AL_MINIMO",
        "El límite quedaría por debajo del monto mínimo de apertura de la agencia.",
    )
