"""E10-03: solicitudes de abastecimiento y descarga de gavetas (ATM.SolicitudEfectivoATM)."""

import json
from typing import Any

from sqlalchemy import Connection, text

Fila = dict[str, Any]

_COLUMNAS = """
    s.IdSolicitud AS id_solicitud, s.IdATM AS id_atm, s.IdBoveda AS id_boveda,
    s.Tipo AS tipo, s.Estado AS estado, s.Monto AS monto, s.DetalleJSON AS detalle,
    s.Observaciones AS observaciones, s.SolicitadoPor AS solicitado_por,
    s.FechaSolicitud AS fecha_solicitud, s.ResueltoPor AS resuelto_por,
    s.FechaResolucion AS fecha_resolucion, s.MotivoRechazo AS motivo_rechazo,
    s.IdAsientoContable AS id_asiento_contable, RTRIM(a.IdAgencia) AS id_agencia
"""


def _fila(f: Any) -> Fila:
    d = dict(f)
    d["gavetas"] = json.loads(d.pop("detalle"))
    return d


def insertar(conn: Connection, datos: Fila) -> int:
    return int(
        conn.execute(
            text("""
            INSERT INTO ATM.SolicitudEfectivoATM
                (IdATM, IdBoveda, Tipo, DetalleJSON, Monto, Observaciones,
                 SolicitadoPor, FechaSolicitud)
            OUTPUT INSERTED.IdSolicitud
            VALUES (:atm, :boveda, :tipo, :detalle, :monto, :obs, :actor, :ahora)
        """),
            datos,
        ).scalar_one()
    )


def obtener(conn: Connection, id_solicitud: int, bloquear: bool = False) -> Fila | None:
    pista = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    f = (
        conn.execute(
            text(
                f"SELECT {_COLUMNAS} FROM ATM.SolicitudEfectivoATM s{pista} "  # nosec B608
                "JOIN ATM.ATM a ON a.IdATM = s.IdATM WHERE s.IdSolicitud = :id"
            ),
            {"id": id_solicitud},
        )
        .mappings()
        .one_or_none()
    )
    return _fila(f) if f is not None else None


def listar(
    conn: Connection, agencias: list[str] | None, id_atm: int | None, estado: str | None
) -> list[Fila]:
    filtros, params = ["1 = 1"], {}
    if id_atm is not None:
        filtros.append("s.IdATM = :atm")
        params["atm"] = id_atm
    if estado is not None:
        filtros.append("s.Estado = :estado")
        params["estado"] = estado
    if agencias is not None:
        if not agencias:
            return []
        marcas = ", ".join(f":ag{i}" for i in range(len(agencias)))
        filtros.append(f"RTRIM(a.IdAgencia) IN ({marcas})")
        params.update({f"ag{i}": v for i, v in enumerate(agencias)})
    filas = conn.execute(
        text(
            f"SELECT TOP (200) {_COLUMNAS} FROM ATM.SolicitudEfectivoATM s "  # nosec B608
            "JOIN ATM.ATM a ON a.IdATM = s.IdATM "
            f"WHERE {' AND '.join(filtros)} ORDER BY s.IdSolicitud DESC"
        ),
        params,
    ).mappings()
    return [_fila(f) for f in filas]


def piezas_por_descargar(conn: Connection, id_atm: int) -> dict[int, int]:
    """Piezas por número de gaveta ya comprometidas en descargas pendientes del ATM."""
    filas = conn.execute(
        text(
            "SELECT DetalleJSON FROM ATM.SolicitudEfectivoATM "
            "WHERE IdATM = :atm AND Tipo = 'Descarga' AND Estado = 'Pendiente'"
        ),
        {"atm": id_atm},
    ).scalars()
    comprometidas: dict[int, int] = {}
    for detalle in filas:
        for g in json.loads(detalle):
            n = g["numero_gaveta"]
            comprometidas[n] = comprometidas.get(n, 0) + g["cantidad"]
    return comprometidas


def resolver(
    conn: Connection,
    id_solicitud: int,
    estado: str,
    actor: int,
    ahora: Any,
    motivo: str | None,
    id_movimiento: int | None,
    id_asiento: int | None,
) -> None:
    conn.execute(
        text("""
            UPDATE ATM.SolicitudEfectivoATM
            SET Estado = :estado, ResueltoPor = :actor, FechaResolucion = :ahora,
                MotivoRechazo = :motivo, IdMovimientoBoveda = :mov,
                IdAsientoContable = :asiento
            WHERE IdSolicitud = :id AND Estado = 'Pendiente'
        """),
        {
            "id": id_solicitud,
            "estado": estado,
            "actor": actor,
            "ahora": ahora,
            "motivo": motivo,
            "mov": id_movimiento,
            "asiento": id_asiento,
        },
    )


def vincular_asiento_gavetas(
    conn: Connection, id_movimiento: int, id_asiento: int
) -> None:
    """Liga al asiento los movimientos de gaveta de una misma salida/entrada de bóveda."""
    conn.execute(
        text(
            "UPDATE ATM.GavetaMovimiento SET IdAsientoContable = :asiento "
            "WHERE IdMovimientoBoveda = :mov"
        ),
        {"asiento": id_asiento, "mov": id_movimiento},
    )
