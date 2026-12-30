"""`Organizacion.Entidad` de SeguridadDB: el registro de entidades de la plataforma."""

from collections.abc import Collection
from typing import Any

from sqlalchemy import (
    Connection,
    column,
    func,
    literal,
    literal_column,
    or_,
    select,
    table,
    text,
    update,
)

from app.core.database.entidad import ENTIDAD_SQL

_PROYECCION = (
    "SELECT IdEntidad, Nombre, RUC, Estado, IdOrganizacionWorkOS, "
    "CONVERT(varchar(36), Referencia) AS Referencia FROM Organizacion.Entidad"
)
_LISTAR = text(_PROYECCION + " ORDER BY IdEntidad")
_OBTENER = text(_PROYECCION + " WHERE IdEntidad = :id")
_BLOQUEAR = text(_PROYECCION + " WITH (UPDLOCK, HOLDLOCK) WHERE IdEntidad = :id")

_AGENCIA = table(
    "Agencia",
    column("IdAgencia"),
    column("TipoAgencia"),
    column("Estado"),
    column("IdEntidad"),
    schema="Organizacion",
)
_USUARIOS = table(
    "Usuarios",
    column("UsuarioID"),
    column("KeyUsuario"),
    column("NombreUsuario"),
    column("Nombres"),
    column("Apellidos"),
    column("Email"),
    column("Cedula"),
    column("RolesWorkOS"),
    column("Estado"),
    column("IdEntidad"),
    schema="Organizacion",
)
# Predicado explícito además de la política de filas
_EN_CURSO = literal_column(ENTIDAD_SQL)

Fila = dict[str, Any]


def listar(conn: Connection) -> list[Fila]:
    return [dict(f) for f in conn.execute(_LISTAR).mappings()]


def obtener(
    conn: Connection, id_entidad: int, *, bloquear: bool = False
) -> Fila | None:
    sentencia = _BLOQUEAR if bloquear else _OBTENER
    fila = conn.execute(sentencia, {"id": id_entidad}).mappings().first()
    return dict(fila) if fila is not None else None


def ruc_en_uso(conn: Connection, ruc: str, salvo: int | None = None) -> bool:
    return (
        conn.scalar(
            text(
                "SELECT TOP (1) 1 FROM Organizacion.Entidad "
                "WHERE RUC = :ruc AND IdEntidad <> :salvo"
            ),
            {"ruc": ruc, "salvo": salvo or 0},
        )
        is not None
    )


def insertar(conn: Connection, nombre: str, ruc: str) -> int:
    """Nace inactiva. El id no es IDENTITY: se toma el siguiente con bloqueo de rango."""
    # Sin SET NOCOUNT: quedaría en la conexión del pool y rowcount saldría -1
    return int(
        conn.execute(
            text("""
                INSERT INTO Organizacion.Entidad (IdEntidad, Nombre, RUC, Estado)
                OUTPUT INSERTED.IdEntidad
                SELECT ISNULL(MAX(IdEntidad), 0) + 1, :nombre, :ruc, 'I'
                FROM Organizacion.Entidad WITH (UPDLOCK, HOLDLOCK)
            """),
            {"nombre": nombre, "ruc": ruc},
        ).scalar_one()
    )


def actualizar(
    conn: Connection, id_entidad: int, nombre: str | None, ruc: str | None, estado: str
) -> None:
    conn.execute(
        text(
            "UPDATE Organizacion.Entidad SET Nombre = :nombre, RUC = :ruc, "
            "Estado = :estado WHERE IdEntidad = :id"
        ),
        {"id": id_entidad, "nombre": nombre, "ruc": ruc, "estado": estado},
    )


def vincular_organizacion(conn: Connection, id_entidad: int, organizacion: str) -> bool:
    """False si otra petición ya la había vinculado."""
    return (
        conn.execute(
            text(
                "UPDATE Organizacion.Entidad SET IdOrganizacionWorkOS = :org "
                "WHERE IdEntidad = :id AND IdOrganizacionWorkOS IS NULL"
            ),
            {"id": id_entidad, "org": organizacion},
        ).rowcount
        == 1
    )


def reemplazar_modulos(conn: Connection, id_entidad: int, modulos: list[str]) -> None:
    conn.execute(
        text("DELETE FROM Organizacion.EntidadModulo WHERE IdEntidad = :id"),
        {"id": id_entidad},
    )
    if modulos:
        conn.execute(
            text(
                "INSERT INTO Organizacion.EntidadModulo (IdEntidad, Modulo) "
                "VALUES (:id, :modulo)"
            ),
            [{"id": id_entidad, "modulo": m} for m in modulos],
        )


def modulos_contratados(conn: Connection, id_entidad: int) -> set[str]:
    return set(
        conn.execute(
            text("SELECT Modulo FROM Organizacion.EntidadModulo WHERE IdEntidad = :id"),
            {"id": id_entidad},
        ).scalars()
    )


def matriz_activa(conn: Connection) -> str | None:
    """Código de la agencia matriz activa de la entidad en curso."""
    valor = conn.scalar(
        select(func.rtrim(_AGENCIA.c.IdAgencia))
        .where(
            _AGENCIA.c.TipoAgencia == "Matriz",
            _AGENCIA.c.Estado == "A",
            _AGENCIA.c.IdEntidad == _EN_CURSO,
        )
        .order_by(_AGENCIA.c.IdAgencia)
        .limit(1)
    )
    return str(valor) if valor else None


def corregir_administrador_sin_vinculo(
    conn: Connection,
    id_usuario: int,
    *,
    username: str,
    nombres: str,
    apellidos: str,
    email: str,
    cedula: str,
) -> None:
    """Solo mientras nunca haya ingresado (KeyUsuario nulo)."""
    conn.execute(
        update(_USUARIOS)
        .where(
            _USUARIOS.c.UsuarioID == id_usuario,
            _USUARIOS.c.KeyUsuario.is_(None),
            _USUARIOS.c.IdEntidad == _EN_CURSO,
        )
        .values(
            NombreUsuario=username,
            Nombres=nombres,
            Apellidos=apellidos,
            Email=email,
            Cedula=cedula,
        )
    )


def administradores(
    conn: Connection, *, habilitado: bool = False, vinculados: Collection[str] = ()
) -> list[int]:
    """UsuarioID de los administradores de la entidad en curso.

    `habilitado`: solo quienes pueden entrar (Activo, o Invitado que aún no ingresó).
    `vinculados`: usuarios de WorkOS con el rol en el proveedor, aunque la copia local
    todavía no lo refleje.
    """
    roles = literal(",") + func.coalesce(_USUARIOS.c.RolesWorkOS, "") + literal(",")
    es_admin = roles.like("%,ADMIN,%")
    if vinculados:
        es_admin = or_(es_admin, _USUARIOS.c.KeyUsuario.in_(sorted(vinculados)))
    consulta = (
        select(_USUARIOS.c.UsuarioID)
        .where(
            or_(_USUARIOS.c.KeyUsuario.is_(None), _USUARIOS.c.KeyUsuario != "sys"),
            es_admin,
            _USUARIOS.c.IdEntidad == _EN_CURSO,
        )
        .order_by(_USUARIOS.c.UsuarioID)
    )
    if habilitado:
        consulta = consulta.where(_USUARIOS.c.Estado.in_(("Invitado", "Activo")))
    return [int(id_) for id_ in conn.scalars(consulta)]


def administradores_sin_vinculo(conn: Connection) -> list[tuple[int, str, str]]:
    """(UsuarioID, usuario, correo) de los administradores que aún no han ingresado."""
    consulta = (
        select(_USUARIOS.c.UsuarioID, _USUARIOS.c.NombreUsuario, _USUARIOS.c.Email)
        .where(
            _USUARIOS.c.UsuarioID.in_(administradores(conn, habilitado=True)),
            _USUARIOS.c.KeyUsuario.is_(None),
            _USUARIOS.c.IdEntidad == _EN_CURSO,
        )
        .order_by(_USUARIOS.c.UsuarioID)
    )
    return [(int(i), str(n), str(e)) for i, n, e in conn.execute(consulta)]


def solicitudes_abiertas(
    conn: Connection, organizacion: str, tipo: str, id_objetivo: str
) -> list[tuple[int, str]]:
    """(IdSolicitud, Estado) de las de roles o de alta sin terminar."""
    filas = conn.execute(
        text("""
            SELECT IdSolicitud, Estado FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion = :org AND TipoObjetivo = :tipo
              AND IdObjetivo = :id AND EnCurso = 1
        """),
        {"org": organizacion, "tipo": tipo, "id": id_objetivo},
    )
    return [(int(id_), str(estado)) for id_, estado in filas]


def usuarios_por_identidad(
    conn: Connection, *, username: str, email: str, cedula: str
) -> list[int]:
    """Usuarios de la entidad en curso con ese usuario, correo o cédula."""
    consulta = select(_USUARIOS.c.UsuarioID).where(
        or_(
            _USUARIOS.c.NombreUsuario == username,
            _USUARIOS.c.Email == email,
            _USUARIOS.c.Cedula == cedula,
        ),
        _USUARIOS.c.IdEntidad == _EN_CURSO,
    )
    return [int(id_) for id_ in conn.scalars(consulta)]


_ACCESOS_POR_ROL = text("""
    SELECT (SELECT COUNT(*) FROM Seguridad.AccesoFuncionRol
            WHERE IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))
               AS Funciones,
           (SELECT COUNT(*) FROM Seguridad.PestanaRol
            WHERE IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))
               AS Pestanas
""")


def accesos_por_rol(conn: Connection) -> Fila:
    """Cuántos accesos por función y por pestaña tiene la entidad en curso."""
    return dict(conn.execute(_ACCESOS_POR_ROL).mappings().one())


# Una tabla Propia cuenta como aislada con FILTER y BLOCK de una política encendida.
# Si el login no ve las definiciones, ninguna cuenta: falla cerrado
_AISLAMIENTO = text("""
    SELECT DB_NAME() AS Base,
           CONVERT(int, SERVERPROPERTY('EngineEdition')) AS Motor,
           (SELECT CONVERT(nvarchar(10), value) FROM sys.extended_properties
            WHERE class = 0 AND name = N'multientidad_desechable') AS Marca,
           IS_ROLEMEMBER(N'multientidad_lectura_total') AS Exento,
           COUNT(*) AS Propias,
           COUNT(*) - COUNT(x.Completa) AS SinAislar
    FROM sys.tables AS t
    JOIN sys.extended_properties AS e
        ON e.class = 1 AND e.major_id = t.object_id AND e.minor_id = 0
       AND e.name = N'multientidad' AND CONVERT(nvarchar(40), e.value) = N'Propia'
    OUTER APPLY (
        SELECT 1 AS Completa
        FROM sys.security_predicates AS d
        JOIN sys.security_policies AS p ON p.object_id = d.object_id
        WHERE d.target_object_id = t.object_id AND p.is_enabled = 1
          AND d.operation_desc IS NULL
          AND d.predicate_definition LIKE N'%Aislamiento%IdEntidad%'
        HAVING COUNT(DISTINCT d.predicate_type_desc) = 2
    ) AS x
""")


def aislamiento(conn: Connection) -> Fila:
    """Motor, nombre y marca de la base de `conn` y cobertura de sus políticas."""
    return dict(conn.execute(_AISLAMIENTO).mappings().one())
