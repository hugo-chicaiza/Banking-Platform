"""NOT-I04.2 · Atención de una alerta de negocio: tomarla, atenderla o reasignarla.

Cada cambio guarda en una sola transacción la alerta, una línea de historial que no se
modifica, el evento de auditoría y, si se reasigna, el aviso al nuevo responsable.
"""

import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sqlalchemy import Connection, DateTime, column, insert, select, table, update

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.core.trazabilidad import trace_id
from app.modules.notificaciones import eventos
from app.modules.notificaciones.alertas_negocio import (
    ALERTA,
    TABLA,
    Alcance,
    AlertaNegocioItem,
    exigir_visible,
    items_de,
)
from app.modules.notificaciones.modelos import con_control
from app.modules.notificaciones.reglas_negocio import (
    CATALOGO,
    Referencia,
    destinatarios,
    exigir_responsable,
    nombres_de_responsables,
)

EVENTO = "NOT_ALERTA_NEGOCIO_ACTUALIZADA"

HISTORIAL = table(
    "AlertaNegocioHistorial",
    column("IdEntidad"),
    column("IdHistorial"),
    column("IdAlerta"),
    column("Accion"),
    column("IdUsuario"),
    column("Comentario"),
    column("IdUsuarioAnterior"),
    column("IdCargoAnterior"),
    column("IdUsuarioNuevo"),
    column("IdCargoNuevo"),
    column("FechaUtc", DateTime),
    column("TraceId"),
    schema="Notificaciones",
)

Accion = Literal["tomar", "atender", "reasignar"]
AccionHistorial = Literal["Tomada", "Atendida", "Reasignada"]
_REGISTRO: dict[Accion, AccionHistorial] = {
    "tomar": "Tomada",
    "atender": "Atendida",
    "reasignar": "Reasignada",
}


def _comentario(texto: str) -> str:
    if con_control(texto):
        raise ValueError("El comentario tiene caracteres no permitidos.")
    # Espacios de ancho cero y similares: el historial mostraría un comentario en blanco
    if all(unicodedata.category(c)[0] in "CZ" for c in texto):
        raise ValueError("Escriba un comentario.")
    # nvarchar cuenta unidades UTF-16, no caracteres
    if len(texto.encode("utf-16-le")) > 1000:
        raise ValueError("El comentario supera los 500 caracteres.")
    return texto


Comentario = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(_comentario),
]


class TomarEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")

    version: Annotated[int, Field(ge=1, le=2_147_483_647)]


class AtenderEntrada(TomarEntrada):
    comentario: Comentario


class ReasignarEntrada(TomarEntrada):
    id_usuario_responsable: Referencia | None = None
    id_cargo_responsable: Referencia | None = None
    comentario: Comentario | None = None

    @model_validator(mode="after")
    def uno_solo(self) -> "ReasignarEntrada":
        if (self.id_usuario_responsable is None) == (self.id_cargo_responsable is None):
            raise ValueError("El responsable es un usuario o un cargo, solo uno.")
        return self


class AlertaHistorialItem(CamelModel):
    accion: AccionHistorial
    nombre_usuario: str | None
    fecha_utc: datetime
    comentario: str | None
    responsable_anterior: str | None
    responsable_nuevo: str | None


class AlertaNegocioDetalle(AlertaNegocioItem):
    historial: list[AlertaHistorialItem]
    acciones: list[Accion]


class Responsable(NamedTuple):
    usuario: int | None
    cargo: int | None


class Cambio(NamedTuple):
    accion: Accion
    version: int
    comentario: str | None = None
    responsable: Responsable | None = None


def _responsable(alerta: Mapping[str, Any]) -> Responsable:
    return Responsable(alerta["IdUsuarioResponsable"], alerta["IdCargoResponsable"])


def _acciones(alcance: Alcance, alerta: Mapping[str, Any]) -> list[Accion]:
    if alerta["Estado"] == "Atendida":
        return []
    acciones: list[Accion] = []
    if alcance.es_responsable(alerta):
        acciones = (
            ["atender"] if alerta["Estado"] != "Pendiente" else ["tomar", "atender"]
        )
    return [*acciones, "reasignar"] if alcance.todas else acciones


def detalle(conn: Connection, alcance: Alcance, id_alerta: int) -> AlertaNegocioDetalle:
    """La alerta con su historial, de lo más antiguo a lo más reciente."""
    alerta = exigir_visible(conn, alcance, id_alerta)
    h = HISTORIAL.c
    filas = conn.execute(
        select(HISTORIAL)
        .where(h.IdEntidad == id_actual(), h.IdAlerta == id_alerta)
        .order_by(h.IdHistorial)
    ).all()
    nombres = nombres_de_responsables(
        [
            _responsable(alerta),
            *((f.IdUsuario, None) for f in filas),
            *((f.IdUsuarioAnterior, f.IdCargoAnterior) for f in filas),
            *((f.IdUsuarioNuevo, f.IdCargoNuevo) for f in filas),
        ]
    )
    (item,) = items_de(conn, [alerta], nombres)
    return AlertaNegocioDetalle(
        **item.model_dump(),
        historial=[
            AlertaHistorialItem(
                accion=f.Accion,
                nombre_usuario=nombres.de(f.IdUsuario, None),
                fecha_utc=f.FechaUtc.replace(tzinfo=UTC),
                comentario=f.Comentario,
                responsable_anterior=nombres.de(f.IdUsuarioAnterior, f.IdCargoAnterior),
                responsable_nuevo=nombres.de(f.IdUsuarioNuevo, f.IdCargoNuevo),
            )
            for f in filas
        ],
        acciones=_acciones(alcance, alerta),
    )


def _exigir_permitido(
    alcance: Alcance, alerta: Mapping[str, Any], cambio: Cambio
) -> None:
    if cambio.accion == "reasignar":
        if not alcance.todas:
            raise problema(
                403, "SIN_PERMISO", "Solo administración o supervisión reasigna."
            )
    elif not alcance.es_responsable(alerta):
        raise problema(
            403,
            "NO_ES_RESPONSABLE",
            "La alerta está a cargo de otra persona. Reasígnela antes de atenderla.",
        )
    if cambio.version != alerta["Version"]:
        raise problema(
            409,
            "ALERTA_DESACTUALIZADA",
            "La alerta cambió. Recárguela antes de continuar.",
        )
    if alerta["Estado"] == "Atendida":
        raise problema(409, "ALERTA_YA_ATENDIDA", "La alerta ya fue atendida.")
    if cambio.accion == "tomar" and alerta["Estado"] != "Pendiente":
        raise problema(409, "ALERTA_YA_EN_ATENCION", "La alerta ya está en atención.")
    if cambio.responsable == _responsable(alerta):
        raise problema(
            409, "MISMO_RESPONSABLE", "La alerta ya está a cargo de ese responsable."
        )


def _valores(alerta: Mapping[str, Any], cambio: Cambio) -> dict[str, Any]:
    if cambio.responsable is not None:
        return {
            "Estado": "Pendiente",
            "IdUsuarioResponsable": cambio.responsable.usuario,
            "IdCargoResponsable": cambio.responsable.cargo,
        }
    if cambio.accion == "tomar":
        return {"Estado": "EnAtencion"}
    # Si la condición ya desapareció, no queda nada que vigilar
    return {"Estado": "Atendida", "Cerrada": 0 if alerta["Vigente"] else 1}


def _a_quien_avisar(alcance: Alcance, cambio: Cambio) -> set[int]:
    """SeguridadDB, antes de la transacción. Comprueba también al nuevo responsable. A quien
    no puede reasignar lo rechaza `_exigir_permitido`, sin decirle si ese responsable existe."""
    if cambio.responsable is None or not alcance.todas:
        return set()
    with get_engine("seguridad").connect() as conn:
        exigir_responsable(conn, *cambio.responsable)
        return destinatarios(conn, *cambio.responsable) - {alcance.usuario}


@contextmanager
def _transaccion(
    conn: Connection, alcance: Alcance, cambio: Cambio
) -> Iterator[set[int]]:
    avisar = _a_quien_avisar(alcance, cambio)
    with conn.begin():
        yield avisar


def cambiar(
    conn: Connection,
    alcance: Alcance,
    usuario: Usuario,
    ip: str,
    id_alerta: int,
    cambio: Cambio,
) -> AlertaNegocioDetalle:
    with (
        auditar(
            EVENTO, TABLA, usuario, ip, f"accion={cambio.accion}", str(id_alerta)
        ) as registro,
        _transaccion(conn, alcance, cambio) as avisar,
    ):
        alerta = exigir_visible(conn, alcance, id_alerta, bloquear=True)
        _exigir_permitido(alcance, alerta, cambio)
        valores = _valores(alerta, cambio)
        conn.execute(
            update(ALERTA)
            .where(ALERTA.c.IdEntidad == id_actual(), ALERTA.c.IdAlerta == id_alerta)
            .values(**valores, Version=alerta["Version"] + 1)
        )
        responsables = {}
        if cambio.responsable is not None:
            anterior, nuevo = _responsable(alerta), cambio.responsable
            responsables = {
                "IdUsuarioAnterior": anterior.usuario,
                "IdCargoAnterior": anterior.cargo,
                "IdUsuarioNuevo": nuevo.usuario,
                "IdCargoNuevo": nuevo.cargo,
            }
        id_historial = conn.execute(
            insert(HISTORIAL)
            .values(
                IdEntidad=id_actual(),
                IdAlerta=id_alerta,
                Accion=_REGISTRO[cambio.accion],
                IdUsuario=alcance.usuario,
                Comentario=cambio.comentario,
                TraceId=trace_id(),
                **responsables,
            )
            .returning(HISTORIAL.c.IdHistorial)
        ).scalar_one()
        if avisar:
            eventos.alerta_negocio_reasignada(
                conn,
                avisar,
                CATALOGO[alerta["CodigoRegla"]].nombre,
                id_alerta,
                id_historial,
            )
        # Sin el comentario: es texto libre y ya está en el historial
        registro.confirmar(
            conn,
            cambios={
                "idHistorial": id_historial,
                "antes": {k: alerta[k] for k in valores},
                "despues": valores,
            },
        )
    return detalle(conn, alcance, id_alerta)


def reasignar(
    conn: Connection,
    alcance: Alcance,
    usuario: Usuario,
    ip: str,
    id_alerta: int,
    datos: ReasignarEntrada,
) -> AlertaNegocioDetalle:
    nuevo = Responsable(datos.id_usuario_responsable, datos.id_cargo_responsable)
    cambio = Cambio("reasignar", datos.version, datos.comentario, nuevo)
    return cambiar(conn, alcance, usuario, ip, id_alerta, cambio)
