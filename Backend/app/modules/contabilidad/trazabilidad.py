"""#456 · Trazabilidad del asiento: quién lo registró, quién lo aprobó y el documento
que lo respalda (CON-05).

- Registro: IdUsuarioCreacion y FechaSistema de AsientoContable (CooperativaDB).
- Aprobación: la solicitud de E0-08 (SeguridadDB), que ya guarda a quien la resolvió. No
  se copia al asiento, así que también la muestran los aprobados antes de este cambio.
  Un asiento manual se aprueba con CON-ASIENTO-MANUAL; el espejo de un reverso, con
  CON-ASIENTO-REVERSO, cuyo objetivo es el asiento original. Los automáticos no pasan
  por aprobación: van en null.

Las dos bases no se cruzan en una consulta: se lee cada una con su conexión. Si
SeguridadDB no responde, la consulta falla; devolver null diría "sin aprobador".
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.core.database.db import get_engine
from app.modules.contabilidad import asientos_manuales, repository
from app.modules.contabilidad.service import ZONA_ECUADOR


def _hora_ecuador(utc: datetime) -> datetime:
    """FechaResolucion es UTC sin zona; FechaSistema, hora de Ecuador sin zona."""
    return utc.replace(tzinfo=UTC).astimezone(ZONA_ECUADOR).replace(tzinfo=None)


def _solicitud_de(asiento: dict[str, Any]) -> tuple[str, int] | None:
    """(código, id objetivo) de la solicitud que aprobó el asiento; None si no hay."""
    if asiento["origen"] != "MANUAL" or asiento["estado"] not in (
        "CONTABILIZADO",
        "REVERSADO",
    ):
        return None
    if asiento["id_asiento_reversion"] is not None:
        return asientos_manuales.CODIGO_REVERSO, asiento["id_asiento_reversion"]
    return asientos_manuales.CODIGO_ASIENTO, asiento["id_asiento_contable"]


def _aprobacion(seg: Connection, codigo: str, id_objetivo: int) -> dict[str, Any]:
    """Quién aprobó y cuándo. Cuenta también Aprobada: el asiento ya se contabilizó y
    solo falta que E0-08 marque la solicitud como Ejecutada."""
    fila = (
        seg.execute(
            text(
                """
                SELECT TOP (1) IdInternoResolutor AS id_usuario,
                       FechaResolucion AS fecha_hora
                FROM Seguridad.SolicitudAprobacion
                WHERE CodigoTransaccion = :codigo AND TipoObjetivo = :tipo
                  AND IdObjetivo = :id AND Estado IN ('Aprobada', 'Ejecutada')
                ORDER BY IdSolicitud DESC
                """
            ),
            {
                "codigo": codigo,
                "tipo": asientos_manuales.TIPO_OBJETIVO,
                "id": str(id_objetivo),
            },
        )
        .mappings()
        .first()
    )
    if fila is None:
        return {"id_usuario": None, "fecha_hora": None}
    return {
        "id_usuario": fila["id_usuario"],
        "fecha_hora": _hora_ecuador(fila["fecha_hora"]),
    }


def _nombres(seg: Connection, ids: set[int]) -> dict[int, str]:
    """Nombre completo por UsuarioID; falta el que no existe o no tiene nombre."""
    if not ids:
        return {}
    filas = seg.execute(
        text(
            """
            SELECT UsuarioID AS id_usuario,
                   LTRIM(RTRIM(CONCAT(Nombres, ' ', Apellidos))) AS nombre
            FROM Organizacion.Usuarios WHERE UsuarioID IN :ids
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": sorted(ids)},
    ).mappings()
    return {fila["id_usuario"]: fila["nombre"] for fila in filas if fila["nombre"]}


def consultar(conn: Connection, asiento: dict[str, Any]) -> dict[str, Any]:
    """Los campos de registro, aprobación y soporte que CON-05 agrega al asiento."""
    registro = repository.registro_asiento(conn, asiento["id_asiento_contable"])
    if registro is None:  # el asiento se acaba de leer y no se borra
        raise RuntimeError("El asiento dejó de existir durante la consulta.")
    documento = (
        repository.documento_soporte(conn, asiento["id_asiento_contable"])
        if asiento["origen"] == "MANUAL"
        else None
    )
    solicitud = _solicitud_de(asiento)
    with get_engine("seguridad").connect() as seg:
        aprobacion: dict[str, Any] = (
            _aprobacion(seg, *solicitud)
            if solicitud is not None
            else {"id_usuario": None, "fecha_hora": None}
        )
        ids = {registro["id_usuario"], aprobacion["id_usuario"]} - {None}
        nombres = _nombres(seg, ids)
    return {
        "id_usuario_registro": registro["id_usuario"],
        "nombre_usuario_registro": nombres.get(registro["id_usuario"]),
        "fecha_hora_registro": registro["fecha_hora"],
        "id_usuario_aprobacion": aprobacion["id_usuario"],
        "nombre_usuario_aprobacion": nombres.get(aprobacion["id_usuario"]),
        "fecha_hora_aprobacion": aprobacion["fecha_hora"],
        "documento_soporte": documento,
    }
