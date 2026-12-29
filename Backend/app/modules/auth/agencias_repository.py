"""SQL parametrizado de asignaciones y contexto; sin cambios WorkOS."""

from typing import Any

from sqlalchemy import Connection, text

_USUARIO_ASIGNACION = text("""
    SELECT AgenciaID, RolesWorkOS FROM Organizacion.Usuarios WHERE UsuarioID=:id
""")
_USUARIO_ASIGNACION_BLOQUEADO = text("""
    SELECT AgenciaID, RolesWorkOS FROM Organizacion.Usuarios WITH (UPDLOCK, ROWLOCK)
    WHERE UsuarioID=:id
""")


def usuario_asignacion(conn: Connection, usuario: int, *, bloquear: bool):
    consulta = _USUARIO_ASIGNACION_BLOQUEADO if bloquear else _USUARIO_ASIGNACION
    return conn.execute(consulta, {"id": usuario}).mappings().first()


# Regla institucional única (E1-04) sobre `Organizacion.Usuarios u`, la misma de
# `asignaciones` y del alcance de sesión: valen las filas activas de UsuarioAgencia; solo
# un usuario que nunca tuvo filas E1-04 conserva su `AgenciaID` anterior. Una asignación
# desactivada o revocada deja su fila (Activo = 0), así que el respaldo no la elude.
SIN_FILAS_E104 = (
    "NOT EXISTS (SELECT 1 FROM Organizacion.UsuarioAgencia x"
    " WHERE x.UsuarioID = u.UsuarioID)"
)
ASIGNADO_A_AGENCIA = (
    "(EXISTS (SELECT 1 FROM Organizacion.UsuarioAgencia a"  # nosec B608 - fragmentos SQL constantes; valores parametrizados
    " WHERE a.UsuarioID = u.UsuarioID AND a.Activo = 1 AND a.IdAgencia = :agencia)"
    f" OR (u.AgenciaID = TRY_CONVERT(int, :agencia) AND {SIN_FILAS_E104}))"
)
PRINCIPAL_VIGENTE = (
    "(u.AgenciaID IS NOT NULL AND ("  # nosec B608 - fragmentos SQL constantes; valores parametrizados
    " EXISTS (SELECT 1 FROM Organizacion.UsuarioAgencia a"
    " WHERE a.UsuarioID = u.UsuarioID AND a.Activo = 1"
    " AND TRY_CONVERT(int, a.IdAgencia) = u.AgenciaID)"
    f" OR {SIN_FILAS_E104}))"
)
_PRINCIPAL_INSTITUCIONAL = text(
    "SELECT RIGHT('000' + CONVERT(varchar(3), u.AgenciaID), 3)"  # nosec B608 - fragmentos SQL constantes; valores parametrizados
    " FROM Organizacion.Usuarios u"
    f" WHERE u.UsuarioID = :id AND {PRINCIPAL_VIGENTE}"
)
_CAJEROS_VIGENTES = text(
    "SELECT TOP (1) 1 FROM Organizacion.Usuarios u"  # nosec B608 - fragmentos SQL constantes; valores parametrizados
    " WHERE u.Estado = 'Activo' AND u.AgenciaID = TRY_CONVERT(int, :agencia)"
    f" AND {PRINCIPAL_VIGENTE}"
    " AND ',' + COALESCE(u.RolesWorkOS, '') + ',' LIKE '%,CAJERO,%'"
)
_SUPERVISORES_VIGENTES = text("""
    SELECT u.UsuarioID FROM Organizacion.Usuarios u
    WHERE u.IdEntidad=:entidad AND u.Estado='Activo'
      AND u.KeyUsuario IS NOT NULL AND u.KeyUsuario <> 'sys'
      AND u.BajaPersonalUTC IS NULL
      AND (u.VigenteDesdeUTC IS NULL OR u.VigenteDesdeUTC <= SYSUTCDATETIME())
      AND (u.VigenteHastaUTC IS NULL OR u.VigenteHastaUTC > SYSUTCDATETIME())
      AND (u.SoporteTemporal=0 OR (u.VigenteDesdeUTC IS NOT NULL AND u.VigenteHastaUTC IS NOT NULL))
      AND ',' + COALESCE(u.RolesWorkOS, '') + ',' LIKE '%,SUPERVISOR,%'
      AND (
        EXISTS (
          SELECT 1 FROM Organizacion.UsuarioAgencia a
          WHERE a.IdEntidad=u.IdEntidad AND a.UsuarioID=u.UsuarioID
            AND a.Activo=1 AND a.IdAgencia=:agencia
        )
        OR (
          u.AgenciaID=TRY_CONVERT(int, :agencia)
          AND NOT EXISTS (
            SELECT 1 FROM Organizacion.UsuarioAgencia a
            WHERE a.IdEntidad=u.IdEntidad AND a.UsuarioID=u.UsuarioID
          )
        )
      )
      AND (:solo_principal=0 OR u.AgenciaID=TRY_CONVERT(int, :agencia))
""")
_ASIGNACIONES = text(
    "SELECT RTRIM(IdAgencia) AS IdAgencia FROM Organizacion.UsuarioAgencia"  # nosec B608 - fragmentos SQL constantes; valores parametrizados
    " WHERE UsuarioID=:id AND Activo=1"
    " UNION ALL SELECT RIGHT('000'+CONVERT(varchar(3),u.AgenciaID),3) AS IdAgencia"
    " FROM Organizacion.Usuarios u WHERE u.UsuarioID=:id AND u.AgenciaID IS NOT NULL"
    f" AND {SIN_FILAS_E104} ORDER BY IdAgencia"
)


def principal_institucional(conn: Connection, usuario: int) -> str | None:
    """Agencia principal vigente según E1-04 (con el respaldo de `AgenciaID`)."""
    return conn.scalar(_PRINCIPAL_INSTITUCIONAL, {"id": usuario})


def tiene_cajeros_vigentes(conn: Connection, agencia: str) -> bool:
    """Cajeros activos cuya agencia principal vigente es `agencia`."""
    return conn.scalar(_CAJEROS_VIGENTES, {"agencia": agencia}) == 1


def supervisores_vigentes(
    conn: Connection, entidad: int, agencia: str, *, solo_principal: bool
) -> list[int]:
    return list(
        conn.scalars(
            _SUPERVISORES_VIGENTES,
            {
                "entidad": entidad,
                "agencia": agencia,
                "solo_principal": int(solo_principal),
            },
        )
    )


def asignaciones(conn: Connection, usuario: int) -> list[str]:
    return list(conn.scalars(_ASIGNACIONES, {"id": usuario}))


def usuario_por_llave(conn: Connection, llave: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            text(
                "SELECT UsuarioID, AgenciaID, Estado FROM Organizacion.Usuarios WHERE KeyUsuario=:llave"
            ),
            {"llave": llave},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def agencias(conn: Connection) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT RTRIM(IdAgencia) AS id_agencia, Codigo AS codigo, "
                "Estado AS estado, TipoAgencia AS tipo_agencia "
                "FROM Organizacion.Agencia ORDER BY IdAgencia"
            )
        ).mappings()
    ]


def nombre_agencia(conn: Connection, agencia: str) -> str | None:
    return conn.scalar(
        text(
            "SELECT Codigo FROM Organizacion.Agencia WHERE IdAgencia = :agencia AND Estado = 'A'"
        ),
        {"agencia": agencia},
    )


def es_matriz(conn: Connection, agencia: str) -> bool:
    return (
        conn.scalar(
            text("""
            SELECT 1 FROM Organizacion.Agencia
            WHERE IdAgencia = :agencia AND Estado = 'A' AND TipoAgencia = 'Matriz'
        """),
            {"agencia": agencia},
        )
        == 1
    )


def version(conn: Connection, usuario: int) -> int:
    return int(
        conn.scalar(
            text(
                "SELECT ISNULL(MAX(IdHistorial),0) FROM Organizacion.UsuarioAgenciaHistorial WHERE UsuarioID=:id"
            ),
            {"id": usuario},
        )
        or 0
    )


def historico(
    conn: Connection,
    usuario: int,
    accion: str,
    agencia: str | None,
    anterior: str | None,
    nueva: str | None,
    actor: int,
    agencia_actor: str | None,
) -> None:
    conn.execute(
        text("""INSERT Organizacion.UsuarioAgenciaHistorial(UsuarioID,IdAgencia,Accion,PrincipalAnterior,PrincipalNueva,RealizadoPor,AgenciaActor)
        VALUES (:id,:agencia,:accion,:anterior,:nueva,:actor,:agencia_actor)"""),
        {
            "id": usuario,
            "agencia": agencia,
            "accion": accion,
            "anterior": anterior,
            "nueva": nueva,
            "actor": actor,
            "agencia_actor": agencia_actor,
        },
    )


def guardar_asignacion(
    conn: Connection, usuario: int, agencia: str, activa: bool, actor: int
) -> None:
    params = {"id": usuario, "agencia": agencia, "activa": activa, "actor": actor}
    conn.execute(
        text("""UPDATE Organizacion.UsuarioAgencia SET Activo=:activa, AsignadoPor=:actor,
        Origen='Administrador', FechaAsignacion=SYSUTCDATETIME() WHERE UsuarioID=:id AND IdAgencia=:agencia;
        IF @@ROWCOUNT=0 INSERT Organizacion.UsuarioAgencia(UsuarioID,IdAgencia,Activo,AsignadoPor,Origen)
        VALUES (:id,:agencia,:activa,:actor,'Administrador');"""),
        params,
    )


def principal(conn: Connection, usuario: int, agencia: str | None) -> None:
    conn.execute(
        text("UPDATE Organizacion.Usuarios SET AgenciaID=:agencia WHERE UsuarioID=:id"),
        {"id": usuario, "agencia": int(agencia) if agencia else None},
    )


def contexto(conn: Connection, sid: bytes, usuario: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            text(
                "SELECT RTRIM(IdAgencia) AS agencia, CASE WHEN ExpiraUTC>SYSUTCDATETIME() THEN 1 ELSE 0 END AS vigente FROM Seguridad.ContextoAgenciaSesion WHERE IdSesionHash=:sid AND UsuarioID=:id"
            ),
            {"sid": sid, "id": usuario},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def guardar_contexto(conn: Connection, sid: bytes, usuario: int, agencia: str) -> None:
    conn.execute(
        text("""UPDATE Seguridad.ContextoAgenciaSesion WITH (UPDLOCK, SERIALIZABLE) SET IdAgencia=:agencia, FechaCambioUTC=SYSUTCDATETIME(),
        ExpiraUTC=DATEADD(hour,8,SYSUTCDATETIME()) WHERE IdSesionHash=:sid AND UsuarioID=:id;
        IF @@ROWCOUNT=0 INSERT Seguridad.ContextoAgenciaSesion(IdSesionHash,UsuarioID,IdAgencia,ExpiraUTC)
        VALUES (:sid,:id,:agencia,DATEADD(hour,8,SYSUTCDATETIME()));"""),
        {"sid": sid, "id": usuario, "agencia": agencia},
    )


def trasladar_contextos_vigentes(
    conn: Connection, usuario: int, anterior: str, nueva: str
) -> None:
    conn.execute(
        text("""
            UPDATE Seguridad.ContextoAgenciaSesion
            SET IdAgencia = :nueva, FechaCambioUTC = SYSUTCDATETIME()
            WHERE UsuarioID = :usuario AND IdAgencia = :anterior
              AND ExpiraUTC > SYSUTCDATETIME()
        """),
        {"usuario": usuario, "anterior": anterior, "nueva": nueva},
    )


def historial(
    conn: Connection, usuario: int, page: int, size: int
) -> tuple[list[dict[str, Any]], int]:
    params = {"id": usuario, "offset": (page - 1) * size, "size": size}
    rows = (
        conn.execute(
            text("""SELECT h.IdHistorial AS id_historial, RTRIM(h.IdAgencia) AS id_agencia, h.Accion AS accion,
        RTRIM(h.PrincipalAnterior) AS principal_anterior,RTRIM(h.PrincipalNueva) AS principal_nueva,
        h.RealizadoPor AS realizado_por,
        NULLIF(LTRIM(RTRIM(CONCAT(a.Nombres,' ',a.Apellidos))), '') AS nombre_actor,
        RTRIM(h.AgenciaActor) AS agencia_actor,h.FechaUTC AS fecha_utc
        FROM Organizacion.UsuarioAgenciaHistorial h
        LEFT JOIN Organizacion.Usuarios a ON a.UsuarioID=h.RealizadoPor
        WHERE h.UsuarioID=:id ORDER BY h.IdHistorial DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),
            params,
        )
        .mappings()
        .all()
    )
    total = conn.scalar(
        text(
            "SELECT COUNT(*) FROM Organizacion.UsuarioAgenciaHistorial WHERE UsuarioID=:id"
        ),
        {"id": usuario},
    )
    return [dict(r) for r in rows], int(total or 0)


def inicializar_contexto(
    conn: Connection, sid: bytes, usuario: int, agencia: str
) -> None:
    conn.execute(
        text("""INSERT Seguridad.ContextoAgenciaSesion(IdSesionHash,UsuarioID,IdAgencia,ExpiraUTC)
        SELECT :sid,:id,:agencia,DATEADD(hour,8,SYSUTCDATETIME())
        WHERE NOT EXISTS (SELECT 1 FROM Seguridad.ContextoAgenciaSesion WITH (UPDLOCK,HOLDLOCK)
                          WHERE IdSesionHash=:sid)"""),
        {"sid": sid, "id": usuario, "agencia": agencia},
    )


def eliminar_contexto(conn: Connection, sid: bytes, usuario: int) -> None:
    conn.execute(
        text(
            "DELETE FROM Seguridad.ContextoAgenciaSesion WHERE IdSesionHash=:sid AND UsuarioID=:id"
        ),
        {"sid": sid, "id": usuario},
    )
