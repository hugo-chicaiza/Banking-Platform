"""Lectura de vínculos que habilitan a un tercero a actuar por el titular."""

from datetime import date
from typing import Literal

from sqlalchemy import Connection, column, or_, select, table, text

from app.core.api.errors import problema
from app.modules.catalogos import vigencias
from app.modules.parametros import general

RolRelacion = Literal["Tutor", "RepresentanteLegal"]
_TIPOS = table(
    "TipoRelacionCliente",
    column("Codigo"),
    column("Estado"),
    column("VigenciaDesde"),
    column("VigenciaHasta"),
    schema="Catalogo",
)


def tipos_para_alta(conn: Connection, fecha: date) -> list[str]:
    consulta = select(_TIPOS.c.Codigo).where(_TIPOS.c.Estado == "A")
    if vigencias.instalada(conn, _TIPOS.fullname):
        consulta = consulta.where(
            or_(_TIPOS.c.VigenciaDesde.is_(None), _TIPOS.c.VigenciaDesde <= fecha),
            or_(_TIPOS.c.VigenciaHasta.is_(None), _TIPOS.c.VigenciaHasta >= fecha),
        )
    return [str(codigo) for codigo in conn.scalars(consulta.order_by(_TIPOS.c.Codigo))]


def tipo_admite_alta(conn: Connection, codigo: str, fecha: date) -> bool:
    if not vigencias.instalada(conn, "Catalogo.TipoRelacionCliente"):
        return True
    return (
        conn.execute(
            text("""
            SELECT 1 FROM Catalogo.TipoRelacionCliente WITH (HOLDLOCK)
            WHERE Codigo=:codigo AND Estado='A'
              AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
              AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
        """),
            {"codigo": codigo, "fecha": fecha},
        ).scalar_one_or_none()
        is not None
    )


def exigir_tipo_para_alta(conn: Connection, codigo: str, fecha: date) -> None:
    if not tipo_admite_alta(conn, codigo, fecha):
        raise problema(
            422, "TIPO_RELACION_NO_VIGENTE", "El tipo de vínculo no está vigente."
        )


def validar_titular_relacion(conn: Connection, cliente: int, *, escritura: bool) -> str:
    sql = (
        "SELECT Estado, TipoCliente FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK) WHERE IdCliente=:id"
        if escritura
        else "SELECT Estado, TipoCliente FROM Clientes.Cliente WHERE IdCliente=:id"
    )
    fila = conn.execute(text(sql), {"id": cliente}).first()
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    if escritura and fila.Estado == "Eliminado":
        raise problema(409, "CLIENTE_ELIMINADO", "Este cliente está eliminado.")
    return str(fila.TipoCliente)


def validar_persona_relacionada(conn: Connection, persona: int, fecha: date) -> None:
    nacimiento = conn.execute(
        text("""
        SELECT FechaNacimiento FROM Clientes.Cliente WITH (HOLDLOCK)
        WHERE IdCliente=:persona AND TipoCliente='Natural' AND Estado='Activo'
    """),
        {"persona": persona},
    ).scalar_one_or_none()
    if nacimiento is None or edad_en(nacimiento, fecha) < edad_mayoria(conn, fecha):
        raise problema(
            422, "RELACIONADO_INVALIDO", "Elige otra persona natural, adulta y activa."
        )


def edad_en(nacimiento: date, fecha: date) -> int:
    return (
        fecha.year
        - nacimiento.year
        - ((fecha.month, fecha.day) < (nacimiento.month, nacimiento.day))
    )


def edad_mayoria(conn: Connection, fecha: date) -> int:
    edad = general.valor(conn, "CLI_EDAD_MAYORIA", fecha)
    if type(edad) is not int or edad < 1:
        raise problema(
            503, "PARAMETRO_INVALIDO", "No se pudo verificar la mayoría de edad."
        )
    return edad


def relacion_vigente(
    conn: Connection, id_cliente: int, tipo: RolRelacion, fecha: date
) -> dict | None:
    filas = (
        conn.execute(
            text("""
            SELECT TOP (2) r.IdRelacion, r.IdClienteRelacionado, r.FechaFin, r.IdArchivoSoporte,
                   c.FechaNacimiento
            FROM Clientes.ClienteRelacion AS r WITH (HOLDLOCK)
            JOIN Catalogo.TipoRelacionCliente AS t WITH (HOLDLOCK)
              ON t.Codigo=r.TipoRelacion AND t.Estado='A'
            JOIN Clientes.Cliente AS c WITH (HOLDLOCK)
              ON c.IdCliente=r.IdClienteRelacionado AND c.Estado='Activo' AND c.TipoCliente='Natural'
            WHERE r.IdCliente=:id AND r.TipoRelacion=:tipo
              AND r.FechaInicio<=:fecha AND (r.FechaFin IS NULL OR r.FechaFin>=:fecha)
            ORDER BY r.FechaInicio DESC, r.IdRelacion DESC
        """),
            {"id": id_cliente, "tipo": tipo, "fecha": fecha},
        )
        .mappings()
        .all()
    )
    if len(filas) > 1:
        raise problema(
            409,
            "RELACION_AMBIGUA",
            "Hay más de una relación vigente para el mismo rol.",
        )
    if not filas or filas[0]["FechaNacimiento"] is None:
        return None
    fila = filas[0]
    return (
        dict(fila)
        if edad_en(fila["FechaNacimiento"], fecha) >= edad_mayoria(conn, fecha)
        else None
    )
