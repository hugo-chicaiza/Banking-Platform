"""Consultas de plantillas y del contenido compuesto de cada envío. Nada hace commit."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Date,
    DateTime,
    Select,
    String,
    Unicode,
    and_,
    case,
    cast,
    column,
    delete,
    func,
    insert,
    literal_column,
    null,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.dialects.mssql import DATETIME2

from app.core.database.entidad import ENTIDAD_SQL, id_actual
from app.modules.notificaciones.modelos import Canal
from app.modules.notificaciones.plantillas import Contenido

_EN_CURSO = literal_column(ENTIDAD_SQL)
_AHORA = cast(func.sysutcdatetime(), DATETIME2(3))

_PLANTILLA = table(
    "Plantilla",
    column("IdEntidad"),
    column("IdPlantilla"),
    column("Evento", String),
    column("Canal", String),
    column("Segmento", String),
    schema="Notificaciones",
)
_VERSION = table(
    "PlantillaVersion",
    column("IdEntidad"),
    column("IdVersion"),
    column("IdPlantilla"),
    column("Numero"),
    column("Asunto", Unicode),
    column("Cuerpo", Unicode),
    column("VigenciaDesde", Date),
    column("VigenciaHasta", Date),
    column("Estado", String),
    column("MotivoRechazo", Unicode),
    column("CreadoPor"),
    column("CreadoUtc", DateTime),
    column("AprobadoPor"),
    column("AprobadoUtc", DateTime),
    column("InicioUtc", DateTime),
    column("FinUtc", DateTime),
    schema="Notificaciones",
)
_ADJUNTO = table(
    "PlantillaAdjunto",
    column("IdEntidad"),
    column("IdAdjunto"),
    column("IdVersion"),
    column("Nombre", Unicode),
    column("Clave", String),
    column("Sha256", String),
    column("Tamano"),
    column("CreadoUtc", DateTime),
    schema="Notificaciones",
)
_COMPOSICION = table(
    "EnvioComposicion",
    column("IdEntidad"),
    column("IdEnvio"),
    column("Monto"),
    column("MotivoSinPlantilla", String),
    column("Traza", String),
    schema="Notificaciones",
)
_CONTENIDO = table(
    "EnvioContenido",
    column("IdEntidad"),
    column("IdEnvio"),
    column("Canal", String),
    column("IdVersion"),
    column("Asunto", Unicode),
    column("Texto", Unicode),
    schema="Notificaciones",
)
_CLIENTE = table(
    "Cliente",
    column("IdEntidad"),
    column("IdCliente"),
    column("TipoCliente"),
    column("Nombres"),
    column("Apellidos"),
    column("RazonSocial"),
    column("FechaNacimiento", Date),
    schema="Clientes",
)
_ABIERTAS = ("Borrador", "EnAprobacion")


def _filas(resultado: Any) -> list[dict[str, Any]]:
    return [{str(k): v for k, v in f.items()} for f in resultado.mappings().all()]


def ahora(conn: Connection) -> datetime:
    return conn.execute(select(_AHORA)).scalar_one()


# --- Composición de un envío -------------------------------------------------------


def persona(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    c = _CLIENTE.c
    filas = _filas(
        conn.execute(
            select(
                c.TipoCliente, c.Nombres, c.Apellidos, c.RazonSocial, c.FechaNacimiento
            ).where(c.IdEntidad == _EN_CURSO, c.IdCliente == id_cliente)
        )
    )
    return filas[0] if filas else None


def utilizables(
    conn: Connection, evento: str, segmento: str
) -> tuple[list[dict[str, Any]], bool]:
    """Las versiones aprobadas y vigentes ahora, y si hay otras aún sin aprobar."""
    p, v = _PLANTILLA.c, _VERSION.c
    filas = _filas(
        conn.execute(
            select(p.Canal, p.Segmento, v.IdVersion, v.Asunto, v.Cuerpo, v.Estado)
            .select_from(
                _PLANTILLA.join(
                    _VERSION,
                    and_(v.IdEntidad == p.IdEntidad, v.IdPlantilla == p.IdPlantilla),
                )
            )
            .where(
                p.IdEntidad == _EN_CURSO,
                p.Evento == evento,
                p.Segmento.in_(("TODOS", segmento)),
                or_(
                    v.Estado.in_(_ABIERTAS),
                    and_(
                        v.Estado == "Aprobada",
                        v.InicioUtc <= _AHORA,
                        or_(v.FinUtc.is_(None), v.FinUtc > _AHORA),
                    ),
                ),
            )
        )
    )
    vigentes = [f for f in filas if f["Estado"] == "Aprobada"]
    return vigentes, len(vigentes) < len(filas)


def guardar_composicion(
    conn: Connection,
    id_envio: int,
    monto: Decimal | None,
    motivo: str | None,
    contenidos: Mapping[Canal, Contenido],
    traza: str,
) -> None:
    conn.execute(
        insert(_COMPOSICION).values(
            IdEnvio=id_envio, Monto=monto, MotivoSinPlantilla=motivo, Traza=traza
        )
    )
    for canal, contenido in contenidos.items():
        conn.execute(
            insert(_CONTENIDO).values(
                IdEnvio=id_envio,
                Canal=canal,
                IdVersion=contenido.id_version,
                Asunto=contenido.asunto,
                Texto=contenido.texto,
            )
        )


def traza(conn: Connection, id_envio: int) -> str | None:
    """El trace ID de la operación que originó el aviso; None en los anteriores a NOT-I02."""
    k = _COMPOSICION.c
    return conn.execute(
        select(k.Traza).where(k.IdEntidad == _EN_CURSO, k.IdEnvio == id_envio)
    ).scalar_one_or_none()


def leer_composicion(
    conn: Connection, id_envio: int
) -> tuple[Decimal | None, str | None, dict[Canal, Contenido]]:
    k, t = _COMPOSICION.c, _CONTENIDO.c
    fila = conn.execute(
        select(k.Monto, k.MotivoSinPlantilla).where(
            k.IdEntidad == _EN_CURSO, k.IdEnvio == id_envio
        )
    ).one_or_none()
    contenidos = {
        f["Canal"]: Contenido(f["IdVersion"], f["Asunto"], f["Texto"])
        for f in _filas(
            conn.execute(
                select(t.Canal, t.IdVersion, t.Asunto, t.Texto).where(
                    t.IdEntidad == _EN_CURSO, t.IdEnvio == id_envio
                )
            )
        )
    }
    if fila is None:
        return None, None, contenidos
    return fila.Monto, fila.MotivoSinPlantilla, contenidos


# --- Administración ----------------------------------------------------------------


def _vigente() -> ColumnElement[bool]:
    v = _VERSION.c
    return and_(
        v.Estado == "Aprobada",
        v.InicioUtc <= _AHORA,
        or_(v.FinUtc.is_(None), v.FinUtc > _AHORA),
    )


def _versiones() -> Select[Any]:
    p, v = _PLANTILLA.c, _VERSION.c
    return select(
        p.Evento,
        p.Canal,
        p.Segmento,
        *(c for c in v if c.name != "IdEntidad"),
        case((_vigente(), literal_column("1")), else_=literal_column("0")).label(
            "Vigente"
        ),
    ).select_from(
        _PLANTILLA.join(
            _VERSION,
            and_(v.IdEntidad == p.IdEntidad, v.IdPlantilla == p.IdPlantilla),
        )
    )


def actuales(conn: Connection, id_plantilla: int | None = None) -> list[dict[str, Any]]:
    """La vigente y la última de cada combinación, o de una sola: dos filas como máximo.

    La abierta, si hay, es siempre la última: no se crea otra hasta cerrarla.
    """
    p, v, otra = _PLANTILLA.c, _VERSION.c, _VERSION.alias("otra").c
    ultima = (
        select(func.max(otra.Numero))
        .where(otra.IdEntidad == v.IdEntidad, otra.IdPlantilla == v.IdPlantilla)
        .correlate(_VERSION)
        .scalar_subquery()
    )
    consulta = _versiones().where(
        v.IdEntidad == _EN_CURSO, or_(_vigente(), v.Numero == ultima)
    )
    if id_plantilla is not None:
        consulta = consulta.where(v.IdPlantilla == id_plantilla)
    return _filas(
        conn.execute(consulta.order_by(p.Evento, p.Canal, p.Segmento, v.Numero.desc()))
    )


def versiones(
    conn: Connection, id_plantilla: int, limite: int, antes_de: int | None = None
) -> list[dict[str, Any]]:
    """Las más recientes primero; con `antes_de`, solo las de número menor."""
    v = _VERSION.c
    consulta = _versiones().where(
        v.IdEntidad == _EN_CURSO, v.IdPlantilla == id_plantilla
    )
    if antes_de is not None:
        consulta = consulta.where(v.Numero < antes_de)
    return _filas(conn.execute(consulta.order_by(v.Numero.desc()).limit(limite)))


def version(
    conn: Connection, id_version: int, *, bloquear: bool = False
) -> dict[str, Any] | None:
    consulta = _versiones().where(
        _VERSION.c.IdEntidad == _EN_CURSO, _VERSION.c.IdVersion == id_version
    )
    if bloquear:
        consulta = consulta.with_hint(_VERSION, "WITH (UPDLOCK, HOLDLOCK)")
    filas = _filas(conn.execute(consulta))
    return filas[0] if filas else None


def plantilla(conn: Connection, evento: str, canal: str, segmento: str) -> int:
    """El id de la combinación; la crea si no existe."""
    p = _PLANTILLA.c
    previa = conn.execute(
        select(p.IdPlantilla)
        .with_hint(_PLANTILLA, "WITH (UPDLOCK, HOLDLOCK)")
        .where(
            p.IdEntidad == _EN_CURSO,
            p.Evento == evento,
            p.Canal == canal,
            p.Segmento == segmento,
        )
    ).scalar_one_or_none()
    if previa is not None:
        return int(previa)
    return int(
        conn.execute(
            insert(_PLANTILLA)
            .values(Evento=evento, Canal=canal, Segmento=segmento)
            .returning(p.IdPlantilla)
        ).scalar_one()
    )


def ultimo_numero(conn: Connection, id_plantilla: int) -> tuple[int, bool]:
    """El mayor número de versión y si queda una abierta."""
    v = _VERSION.c
    abierta = case((v.Estado.in_(_ABIERTAS), literal_column("1")))
    numero, abiertas = conn.execute(
        select(func.max(v.Numero), func.count(abierta)).where(
            v.IdEntidad == _EN_CURSO, v.IdPlantilla == id_plantilla
        )
    ).one()
    return numero or 0, abiertas > 0


def insertar_version(
    conn: Connection, id_plantilla: int, numero: int, datos: Mapping[str, Any]
) -> int:
    # Sin OUTPUT: SQL Server no lo admite en una tabla con trigger de INSERT
    conn.execute(
        insert(_VERSION).values(IdPlantilla=id_plantilla, Numero=numero, **datos)
    )
    v = _VERSION.c
    return int(
        conn.execute(
            select(v.IdVersion).where(
                v.IdEntidad == _EN_CURSO,
                v.IdPlantilla == id_plantilla,
                v.Numero == numero,
            )
        ).scalar_one()
    )


def actualizar_version(
    conn: Connection, id_version: int, valores: Mapping[str, Any]
) -> None:
    conn.execute(
        update(_VERSION)
        .where(_VERSION.c.IdEntidad == _EN_CURSO, _VERSION.c.IdVersion == id_version)
        .values(**{k: null() if v is None else v for k, v in valores.items()})
    )


def cerrar_vigencias(
    conn: Connection, id_plantilla: int, excepto: int, inicio: datetime
) -> None:
    """La nueva reemplaza a la vigente desde `inicio`; una programada para después queda
    sin efecto (termina cuando empieza)."""
    v = _VERSION.c
    conn.execute(
        update(_VERSION)
        .where(
            v.IdEntidad == _EN_CURSO,
            v.IdPlantilla == id_plantilla,
            v.IdVersion != excepto,
            v.Estado == "Aprobada",
            or_(v.FinUtc.is_(None), v.FinUtc > inicio),
        )
        .values(FinUtc=case((v.InicioUtc > inicio, v.InicioUtc), else_=inicio))
    )


# --- Adjuntos ----------------------------------------------------------------------


def adjuntos(conn: Connection, ids_version: Sequence[int]) -> list[dict[str, Any]]:
    a = _ADJUNTO.c
    if not ids_version:
        return []
    return _filas(
        conn.execute(
            select(a.IdVersion, a.IdAdjunto, a.Nombre, a.Clave, a.Sha256, a.Tamano)
            .where(a.IdEntidad == _EN_CURSO, a.IdVersion.in_(ids_version))
            .order_by(a.IdAdjunto)
        )
    )


def reservar_cuota(conn: Connection, por: int) -> bool:
    """Las cargas de una persona pasan de una en una hasta el fin de la transacción: dos a
    la vez, en borradores distintos, no superan el máximo. False si no hubo turno."""
    resultado = conn.execute(
        text("""
        SET NOCOUNT ON;
        DECLARE @resultado int;
        EXEC @resultado = sys.sp_getapplock @Resource=:recurso, @LockMode='Exclusive',
            @LockOwner='Transaction', @LockTimeout=5000;
        SELECT @resultado;
        """),
        {"recurso": f"not-adjuntos:{id_actual()}:{por}"},
    ).scalar_one()
    return int(resultado) >= 0


def adjuntos_recientes(conn: Connection, por: int, dias: int) -> int:
    """Los que una persona subió en esos días y siguen guardados. Solo quien creó la
    versión le agrega archivos."""
    a, v = _ADJUNTO.c, _VERSION.c
    desde = func.dateadd(literal_column("day"), -dias, func.sysutcdatetime())
    return conn.execute(
        select(func.count())
        .select_from(
            _ADJUNTO.join(
                _VERSION, and_(v.IdEntidad == a.IdEntidad, v.IdVersion == a.IdVersion)
            )
        )
        .where(a.IdEntidad == _EN_CURSO, v.CreadoPor == por, a.CreadoUtc > desde)
    ).scalar_one()


def insertar_adjunto(
    conn: Connection,
    id_version: int,
    *,
    nombre: str,
    clave: str,
    sha256: str,
    tamano: int,
) -> int:
    conn.execute(
        insert(_ADJUNTO).values(
            IdVersion=id_version,
            Nombre=nombre,
            Clave=clave,
            Sha256=sha256,
            Tamano=tamano,
        )
    )
    a = _ADJUNTO.c
    return int(
        conn.execute(
            select(a.IdAdjunto).where(
                a.IdEntidad == _EN_CURSO,
                a.IdVersion == id_version,
                a.Sha256 == sha256,
            )
        ).scalar_one()
    )


def quitar_adjunto(conn: Connection, id_adjunto: int) -> None:
    conn.execute(
        delete(_ADJUNTO).where(
            _ADJUNTO.c.IdEntidad == _EN_CURSO, _ADJUNTO.c.IdAdjunto == id_adjunto
        )
    )


def en_utc(fecha: date, desfase: Any) -> datetime:
    """La medianoche de Ecuador de ese día, en UTC."""
    return datetime.combine(fecha, datetime.min.time()) + desfase
