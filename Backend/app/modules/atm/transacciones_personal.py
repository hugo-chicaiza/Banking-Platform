"""E10-E: transacciones de un terminal para el personal (solo lectura).

PCI: la tarjeta sale solo como `****` + últimos 4 dígitos; nunca el número, su hash ni su
token. Tampoco se devuelven números de cuenta. Las consultas de saldo no se listan.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.schemas import CamelModel, Money

_BASE = """
    FROM Transacciones.Transaccion t
    LEFT JOIN Tarjeta.Tarjeta k ON k.IdTarjeta = t.IdTarjeta
    WHERE t.IdATM = :atm AND t.TipoTransaccion <> 'Consulta'
      AND (:desde IS NULL OR t.FechaSistema >= :desde)
      AND (:hasta IS NULL OR t.FechaSistema <= :hasta)
      AND (:estado IS NULL OR t.Estado = :estado)
      AND (:tipo IS NULL
           OR (:tipo = 'Reverso' AND t.TipoOperacion = 'Reverso')
           OR (:tipo <> 'Reverso' AND t.TipoOperacion <> 'Reverso' AND t.TipoTransaccion = :tipo))
"""


class TransaccionTerminal(CamelModel):
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str
    tipo_operacion: str
    estado: str
    monto: Money
    tarjeta: str | None = None
    codigo_respuesta: str | None = None
    id_transaccion_relacionada: int | None = None
    fecha_hora_sistema: datetime


class PageTransaccionTerminal(CamelModel):
    items: list[TransaccionTerminal]
    page: int
    page_size: int
    total: int


def _fila(f: Any) -> TransaccionTerminal:
    return TransaccionTerminal(
        id_transaccion=f["IdTransaccion"],
        numero_comprobante=str(f["NumeroComprobante"]).strip(),
        tipo_transaccion=f["TipoTransaccion"],
        tipo_operacion=f["TipoOperacion"],
        estado=f["Estado"],
        monto=f["Monto"],
        tarjeta=f["Ultimos4"] and "****" + str(f["Ultimos4"]),
        codigo_respuesta=f["CodigoRespuesta"] and str(f["CodigoRespuesta"]).strip(),
        id_transaccion_relacionada=f["IdTransaccionRelacionada"],
        fecha_hora_sistema=f["FechaHoraSistema"],
    )


def listar(
    conn: Connection,
    id_atm: int,
    desde: date | None,
    hasta: date | None,
    tipo: str | None,
    estado: str | None,
    page: int,
    page_size: int,
) -> PageTransaccionTerminal:
    params: dict[str, Any] = {
        "atm": id_atm,
        "desde": desde,
        "hasta": hasta,
        "tipo": tipo,
        "estado": estado,
    }
    total = conn.execute(text("SELECT COUNT(*) " + _BASE), params).scalar_one()  # nosec B608
    filas = conn.execute(
        text(
            "SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.TipoOperacion, "
            "t.Estado, t.Monto, RIGHT(RTRIM(k.NumeroEnmascarado), 4) AS Ultimos4, "
            "t.CodigoRespuesta, t.IdTransaccionRelacionada, t.FechaHoraSistema "
            + _BASE
            + "ORDER BY t.FechaHoraSistema DESC, t.IdTransaccion DESC "
            "OFFSET :fila ROWS FETCH NEXT :limite ROWS ONLY"
        ),
        {**params, "fila": (page - 1) * page_size, "limite": page_size},
    ).mappings()
    return PageTransaccionTerminal(
        items=[_fila(f) for f in filas],
        page=page,
        page_size=page_size,
        total=int(total),
    )
