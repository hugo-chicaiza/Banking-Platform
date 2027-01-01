"""SQL de AUT-01 (vínculo) y AUT-05..09 (usuarios internos).

SeguridadDB: Organizacion.Usuarios y Seguridad.Bloqueos. CooperativaDB: agencias. La
asignación de cajeros es la de E1-04; Caja.CajerosAsignadosAgencia queda como historia.
Solo consultas fijas: los filtros opcionales van como `(:x IS NULL OR ...)` y el orden
con CASE, nunca texto concatenado.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import Connection, RowMapping, bindparam, text

from app.core.database.entidad import declarar_recurso

Fila = RowMapping


def bloquear_ingreso(conn: Connection, usuario: int) -> bool:
    resultado = conn.scalar(
        text("""
        DECLARE @resultado int;
        EXEC @resultado = sys.sp_getapplock @Resource = :recurso,
            @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 10000;
        SELECT @resultado;
        """),
        {"recurso": f"E107_INGRESO:{usuario}"},
    )
    return resultado is not None and resultado >= 0


def invalidar_sesion(
    conn: Connection,
    huella: bytes,
    motivo: Literal["Reemplazada", "Logout", "Administrador", "Inactividad", "Maximo"],
) -> None:
    conn.execute(
        text(
            "DELETE TOP (100) FROM Seguridad.SesionInvalidada WHERE ExpiraUTC <= SYSUTCDATETIME()"
        )
    )
    conn.execute(
        text("""
            INSERT Seguridad.SesionInvalidada (HuellaSesion, Motivo, ExpiraUTC)
            SELECT :huella, :motivo, DATEADD(day, 1, SYSUTCDATETIME())
            WHERE NOT EXISTS (
                SELECT 1 FROM Seguridad.SesionInvalidada WITH (UPDLOCK, HOLDLOCK)
                WHERE HuellaSesion = :huella
            );
        """),
        {"huella": huella, "motivo": motivo},
    )


def sincronizacion_pendiente(
    conn: Connection, usuario: int, operacion: str | None = None
) -> bool:
    return (
        conn.scalar(
            text("""
            SELECT TOP (1) 1 FROM Seguridad.SincronizacionProveedor
            WHERE UsuarioID=:id AND Estado='Pendiente'
              AND (:op IS NULL OR Operacion=:op)
        """),
            {"id": usuario, "op": operacion},
        )
        == 1
    )


def cambio_roles_en_recuperacion(
    conn: Connection,
    usuario: int,
    organizacion: str,
    ignorar_administrador: bool = False,
) -> bool:
    return (
        conn.scalar(
            text("""
            SELECT TOP (1) 1
            FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion = :org
              AND CodigoTransaccion IN ('SEG-USUARIO-ROLES',
                  CASE WHEN :sin_admin = 1 THEN 'SEG-USUARIO-ROLES'
                       ELSE 'SEG-ADMIN-ROL' END)
              AND TipoObjetivo = 'UsuarioRoles' AND IdObjetivo = :id
              AND Estado = 'Aprobada'
        """),
            {
                "org": organizacion,
                "id": str(usuario),
                "sin_admin": int(ignorar_administrador),
            },
        )
        == 1
    )


def solicitud_pendiente(
    conn: Connection, organizacion: str, tipo: str, objetivo: str
) -> bool:
    """Otra solicitud sin decidir sobre la misma persona, con otro tipo de objetivo.

    La cola ya impide repetirla dentro del mismo tipo.
    """
    return (
        conn.scalar(
            text("""
            SELECT TOP (1) 1
            FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
            WHERE IdOrganizacion=:org AND TipoObjetivo=:tipo AND IdObjetivo=:id
              AND Estado='Pendiente'
        """),
            {"org": organizacion, "tipo": tipo, "id": objetivo},
        )
        == 1
    )


def bloquear_cambios_administrativos(conn: Connection) -> bool:
    resultado = conn.scalar(
        text(f"""
        {declarar_recurso("N'E104_ADMIN_ACTIVO'")}
        DECLARE @resultado int;
        EXEC @resultado = sys.sp_getapplock
            @Resource = @recurso, @LockMode = 'Exclusive',
            @LockOwner = 'Transaction', @LockTimeout = 10000;
        SELECT @resultado;
    """)
    )
    return resultado is not None and resultado >= 0


# --- AUT-01: vínculo con WorkOS ------------------------------------------------------


def vincular(conn: Connection, id_workos: str, email: str) -> bool:
    """Guarda KeyUsuario en el usuario Activo de ese email que aún no tiene vínculo.

    False si no hay a quién vincular o si el id de WorkOS ya está vinculado.
    """
    resultado = conn.execute(
        text(
            """
            UPDATE Organizacion.Usuarios
            SET KeyUsuario = :id_workos
            WHERE Email = :email
              AND KeyUsuario IS NULL
              AND Estado = 'Activo'
              AND NOT EXISTS (
                  SELECT 1 FROM Organizacion.Usuarios WHERE KeyUsuario = :id_workos
              )
            """
        ),
        {"id_workos": id_workos, "email": email},
    )
    return resultado.rowcount == 1


def invitado_para_ingreso(conn: Connection, id_workos: str, email: str) -> int | None:
    """Corre en cada ingreso. Primero sin bloquear: la lectura con UPDLOCK espera a
    cualquier cambio de usuarios en curso y detendría también a quien no tiene
    invitación pendiente."""
    params = {"id_workos": id_workos, "email": email}
    hay = conn.scalar(
        text("""
            SELECT UsuarioID FROM Organizacion.Usuarios
            WHERE Email=:email AND Estado='Invitado' AND AgenciaID BETWEEN 1 AND 999
              AND (KeyUsuario IS NULL OR KeyUsuario=:id_workos)
        """),
        params,
    )
    if hay is None:
        return None
    return conn.scalar(
        text("""
            SELECT UsuarioID FROM Organizacion.Usuarios WITH (UPDLOCK,HOLDLOCK)
            WHERE Email=:email AND Estado='Invitado' AND AgenciaID BETWEEN 1 AND 999
              AND (KeyUsuario IS NULL OR KeyUsuario=:id_workos)
        """),
        params,
    )


def activar_invitado(conn: Connection, id_workos: str, email: str) -> bool:
    resultado = conn.execute(
        text("""
            UPDATE usuario
            SET KeyUsuario=:id_workos, Estado='Activo'
            FROM Organizacion.Usuarios usuario
            WHERE usuario.Email=:email AND usuario.Estado='Invitado'
              AND usuario.AgenciaID BETWEEN 1 AND 999
              AND (usuario.KeyUsuario IS NULL OR usuario.KeyUsuario=:id_workos)
              AND NOT EXISTS (
                  SELECT 1 FROM Organizacion.Usuarios
                  WHERE KeyUsuario=:id_workos AND UsuarioID<>usuario.UsuarioID
              )
        """),
        {"id_workos": id_workos, "email": email},
    )
    return resultado.rowcount == 1


def invitacion_en_conciliacion(conn: Connection, email: str) -> bool:
    return (
        conn.scalar(
            text("""
            SELECT TOP (1) 1
            FROM Seguridad.SincronizacionProveedor s
            JOIN Organizacion.Usuarios u WITH (UPDLOCK, HOLDLOCK) ON u.UsuarioID=s.UsuarioID
            WHERE s.Operacion='Invitar' AND s.Estado='Pendiente'
              AND (u.Email=:correo OR s.CorreoAlterno=:correo)
        """),
            {"correo": email},
        )
        == 1
    )


def vinculado_a_otro(conn: Connection, id_workos: str, id_usuario: int) -> bool:
    """True si ese id de WorkOS ya es el KeyUsuario de otro usuario interno."""
    return (
        conn.execute(
            text(
                "SELECT 1 FROM Organizacion.Usuarios "
                "WHERE KeyUsuario = :id_workos AND UsuarioID <> :id_usuario"
            ),
            {"id_workos": id_workos, "id_usuario": id_usuario},
        ).first()
        is not None
    )


def vincular_por_id(conn: Connection, id_usuario: int, id_workos: str) -> bool:
    """Guarda KeyUsuario en ese usuario si aún no tiene vínculo (AUT-08/09)."""
    resultado = conn.execute(
        text(
            "UPDATE Organizacion.Usuarios SET KeyUsuario = :id_workos "
            "WHERE UsuarioID = :id_usuario AND KeyUsuario IS NULL"
        ),
        {"id_workos": id_workos, "id_usuario": id_usuario},
    )
    return resultado.rowcount == 1


def registrar_acceso(conn: Connection, id_workos: str) -> None:
    conn.execute(
        text(
            "UPDATE Organizacion.Usuarios SET UltimoAcceso = GETDATE() "
            "WHERE KeyUsuario = :id_workos"
        ),
        {"id_workos": id_workos},
    )


# --- AUT-05: listado -----------------------------------------------------------------

# Los mismos filtros en las dos consultas: si cambia uno, cambiar el otro
_CONTAR = text(
    """
    SELECT COUNT_BIG(*)
    FROM Organizacion.Usuarios
    WHERE (KeyUsuario IS NULL OR KeyUsuario <> 'sys')  -- `sys` es del sistema, no del directorio
      AND (:q IS NULL
           OR NombreUsuario LIKE :q ESCAPE '\\'
           OR Nombres LIKE :q ESCAPE '\\'
           OR Apellidos LIKE :q ESCAPE '\\'
           OR (:incluir_correo = 1 AND Email LIKE :q ESCAPE '\\'))
      AND (:estado IS NULL OR Estado = :estado)
      AND (:id_usuario IS NULL OR UsuarioID = :id_usuario)
      AND (:nombre IS NULL OR CONCAT(Nombres, ' ', Apellidos) LIKE :nombre ESCAPE '\\')
      AND (:agencia IS NULL OR AgenciaID = :agencia)
      AND (:rol IS NULL OR ',' + RolesWorkOS + ',' LIKE '%,' + :rol + ',%')
      AND (:vinculado IS NULL
           OR (:vinculado = 1 AND KeyUsuario IS NOT NULL)
           OR (:vinculado = 0 AND KeyUsuario IS NULL))
    """
)

_LISTAR = text(
    """
    SELECT UsuarioID, NombreUsuario, Nombres, Apellidos,
           CASE WHEN :incluir_correo = 1 THEN Email ELSE '' END AS Email,
           Estado, FechaCreacion, UltimoAcceso, Cedula, AgenciaID, KeyUsuario, RolesWorkOS
    FROM Organizacion.Usuarios
    WHERE (KeyUsuario IS NULL OR KeyUsuario <> 'sys')
      AND (:q IS NULL
           OR NombreUsuario LIKE :q ESCAPE '\\'
           OR Nombres LIKE :q ESCAPE '\\'
           OR Apellidos LIKE :q ESCAPE '\\'
           OR (:incluir_correo = 1 AND Email LIKE :q ESCAPE '\\'))
      AND (:estado IS NULL OR Estado = :estado)
      AND (:id_usuario IS NULL OR UsuarioID = :id_usuario)
      AND (:nombre IS NULL OR CONCAT(Nombres, ' ', Apellidos) LIKE :nombre ESCAPE '\\')
      AND (:agencia IS NULL OR AgenciaID = :agencia)
      AND (:rol IS NULL OR ',' + RolesWorkOS + ',' LIKE '%,' + :rol + ',%')
      AND (:vinculado IS NULL
           OR (:vinculado = 1 AND KeyUsuario IS NOT NULL)
           OR (:vinculado = 0 AND KeyUsuario IS NULL))
    ORDER BY
        CASE WHEN :orden = 'idUsuario,asc' THEN UsuarioID END ASC,
        CASE WHEN :orden = 'idUsuario,desc' THEN UsuarioID END DESC,
        CASE WHEN :orden = 'idAgencia,asc' THEN AgenciaID END ASC,
        CASE WHEN :orden = 'idAgencia,desc' THEN AgenciaID END DESC,
        CASE WHEN :orden = 'roles,asc' THEN RolesWorkOS END ASC,
        CASE WHEN :orden = 'roles,desc' THEN RolesWorkOS END DESC,
        CASE WHEN :orden = 'username,asc' THEN NombreUsuario END ASC,
        CASE WHEN :orden = 'username,desc' THEN NombreUsuario END DESC,
        CASE WHEN :orden = 'nombres,asc' THEN CONCAT(Nombres, ' ', Apellidos) END ASC,
        CASE WHEN :orden = 'nombres,desc' THEN CONCAT(Nombres, ' ', Apellidos) END DESC,
        CASE WHEN :orden = 'apellidos,asc' THEN Apellidos END ASC,
        CASE WHEN :orden = 'apellidos,desc' THEN Apellidos END DESC,
        CASE WHEN :incluir_correo = 1 AND :orden = 'email,asc' THEN Email END ASC,
        CASE WHEN :incluir_correo = 1 AND :orden = 'email,desc' THEN Email END DESC,
        CASE WHEN :orden = 'estado,asc' THEN Estado END ASC,
        CASE WHEN :orden = 'estado,desc' THEN Estado END DESC,
        CASE WHEN :orden = 'fechaCreacion,asc' THEN FechaCreacion END ASC,
        CASE WHEN :orden = 'fechaCreacion,desc' THEN FechaCreacion END DESC,
        UsuarioID DESC
    OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY
    """
)


def _patron(q: str | None) -> str | None:
    if not q:
        return None
    # Comodines de LIKE en SQL Server: % _ [ (se escapan con ESCAPE '\')
    escapado = q
    for caracter in ("\\", "%", "_", "["):
        escapado = escapado.replace(caracter, "\\" + caracter)
    return "%" + escapado + "%"


def listar_usuarios(
    conn: Connection,
    *,
    q: str | None,
    estado: str | None,
    agencia_id: int | None,
    rol: str | None,
    vinculado: bool | None,
    orden: str,
    page: int,
    page_size: int,
    id_usuario: int | None = None,
    nombre: str | None = None,
    incluir_correo: bool = True,
) -> tuple[list[Fila], int]:
    filtros: dict[str, Any] = {
        "q": _patron(q),
        "incluir_correo": int(incluir_correo),
        "id_usuario": id_usuario,
        "nombre": _patron(nombre),
        "estado": estado,
        "agencia": agencia_id,
        "rol": rol,
        "vinculado": None if vinculado is None else int(vinculado),
    }
    total = conn.execute(_CONTAR, filtros).scalar_one()
    filas = (
        conn.execute(
            _LISTAR,
            {
                **filtros,
                "orden": orden,
                "offset": (page - 1) * page_size,
                "page_size": page_size,
            },
        )
        .mappings()
        .all()
    )
    return list(filas), int(total)


# --- AUT-06..09: un usuario ----------------------------------------------------------

_OBTENER = text(
    """
    SELECT UsuarioID, NombreUsuario, Nombres, Apellidos, Email, Estado, FechaCreacion,
           UltimoAcceso, Cedula, AgenciaID, KeyUsuario, RolesWorkOS
    FROM Organizacion.Usuarios
    WHERE UsuarioID = :id
    """
)
# UPDLOCK: dos administradores no editan el mismo usuario a la vez
_OBTENER_BLOQUEANDO = text(
    """
    SELECT UsuarioID, NombreUsuario, Nombres, Apellidos, Email, Estado, FechaCreacion,
           UltimoAcceso, Cedula, AgenciaID, KeyUsuario, RolesWorkOS, BajaPersonalUTC
    FROM Organizacion.Usuarios WITH (UPDLOCK, ROWLOCK)
    WHERE UsuarioID = :id
    """
)


def obtener_usuario(
    conn: Connection, id_usuario: int, bloquear: bool = False
) -> Fila | None:
    consulta = _OBTENER_BLOQUEANDO if bloquear else _OBTENER
    return conn.execute(consulta, {"id": id_usuario}).mappings().first()


def existe_duplicado(
    conn: Connection,
    *,
    username: str | None,
    email: str | None,
    cedula: str | None,
    excluir_id: int | None = None,
) -> bool:
    fila = conn.execute(
        text(
            """
            SELECT TOP (1) 1
            FROM Organizacion.Usuarios
            WHERE (:excluir IS NULL OR UsuarioID <> :excluir)
              AND (NombreUsuario = :username OR Email = :email OR Cedula = :cedula)
            """
        ),
        {
            "username": username,
            "email": email,
            "cedula": cedula,
            "excluir": excluir_id,
        },
    ).first()
    return fila is not None


def insertar_usuario(
    conn: Connection,
    *,
    username: str,
    nombres: str,
    apellidos: str,
    email: str,
    cedula: str,
    agencia_id: int,
    rol: str,
) -> int:
    """KeyUsuario queda NULL hasta el primer login (vínculo)."""
    return int(
        conn.execute(
            text(
                """
                INSERT INTO Organizacion.Usuarios (
                    NombreUsuario, Nombres, Apellidos, Email, Estado,
                    IntentosFallidos, Cedula, AgenciaID, RolesWorkOS
                )
                OUTPUT INSERTED.UsuarioID
                VALUES (
                    :username, :nombres, :apellidos, :email, 'Invitado',
                    0, :cedula, :agencia, :rol
                )
                """
            ),
            {
                "username": username,
                "nombres": nombres,
                "apellidos": apellidos,
                "email": email,
                "cedula": cedula,
                "agencia": agencia_id,
                "rol": rol,
            },
        ).scalar_one()
    )


def actualizar_usuario(
    conn: Connection,
    id_usuario: int,
    *,
    nombres: str | None,
    apellidos: str | None,
    email: str | None,
    estado: str | None,
    agencia_id: int | None,
) -> None:
    """None = sin cambio. Al desbloquear se reinician los intentos fallidos."""
    conn.execute(
        text(
            """
            UPDATE Organizacion.Usuarios
            SET Nombres = COALESCE(:nombres, Nombres),
                Apellidos = COALESCE(:apellidos, Apellidos),
                Email = COALESCE(:email, Email),
                IntentosFallidos = CASE
                    WHEN :estado = 'Activo' AND Estado = 'Bloqueado' THEN 0
                    ELSE IntentosFallidos
                END,
                Estado = COALESCE(:estado, Estado),
                AgenciaID = COALESCE(:agencia, AgenciaID)
            WHERE UsuarioID = :id
            """
        ),
        {
            "id": id_usuario,
            "nombres": nombres,
            "apellidos": apellidos,
            "email": email,
            "estado": estado,
            "agencia": agencia_id,
        },
    )


def actualizar_rol(conn: Connection, id_usuario: int, rol: str) -> None:
    conn.execute(
        text(
            "UPDATE Organizacion.Usuarios SET RolesWorkOS = :rol WHERE UsuarioID = :id"
        ),
        {"id": id_usuario, "rol": rol},
    )


def contar_activos_vinculados(
    conn: Connection, ids_workos: Sequence[str], excluir_id: int
) -> int:
    """Usuarios Activo cuya KeyUsuario está en la lista, sin contar a excluir_id."""
    if not ids_workos:
        return 0
    consulta = text(
        """
        SELECT COUNT_BIG(*)
        FROM Organizacion.Usuarios
        WHERE Estado = 'Activo'
          AND KeyUsuario IN :ids
          AND UsuarioID <> :excluir
        """
    ).bindparams(bindparam("ids", expanding=True))
    return int(
        conn.execute(
            consulta, {"ids": list(ids_workos), "excluir": excluir_id}
        ).scalar_one()
    )


# --- Seguridad.Bloqueos (AUT-08) -----------------------------------------------------


def bloqueo_vigente(conn: Connection, id_usuario: int) -> Fila | None:
    return (
        conn.execute(
            text(
                """
                SELECT TOP (1) BloqueoID, MotivoBloqueo, FechaBloqueo, Observaciones
                FROM Seguridad.Bloqueos
                WHERE UsuarioID = :id AND FechaDesbloqueo IS NULL
                ORDER BY FechaBloqueo DESC, BloqueoID DESC
                """
            ),
            {"id": id_usuario},
        )
        .mappings()
        .first()
    )


def abrir_bloqueo(
    conn: Connection,
    id_usuario: int,
    *,
    motivo: str,
    observaciones: str | None,
    bloqueado_por: int,
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO Seguridad.Bloqueos (
                UsuarioID, MotivoBloqueo, BloqueadoPor, Observaciones
            )
            VALUES (:id, :motivo, :por, :observaciones)
            """
        ),
        {
            "id": id_usuario,
            "motivo": motivo,
            "por": bloqueado_por,
            "observaciones": observaciones,
        },
    )


def cerrar_bloqueos(conn: Connection, id_usuario: int, desbloqueado_por: int) -> None:
    conn.execute(
        text(
            """
            UPDATE Seguridad.Bloqueos
            SET FechaDesbloqueo = GETDATE(), DesbloqueadoPor = :por
            WHERE UsuarioID = :id AND FechaDesbloqueo IS NULL
            """
        ),
        {"id": id_usuario, "por": desbloqueado_por},
    )


# --- CooperativaDB: agencias y asignación de cajeros ---------------------------------


def agencia_activa(conn: Connection, id_agencia: str) -> bool:
    fila = conn.execute(
        text(
            "SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia = :id AND Estado = 'A'"
        ),
        {"id": id_agencia},
    ).first()
    return fila is not None


def ingreso_anterior(conn: Connection, usuario: int, sesion: str) -> datetime | None:
    ingreso = conn.scalar(
        text("""
            WITH Actual AS (
                SELECT TOP (1) AuditoriaID
                FROM Auditoria.Auditoria
                WHERE UsuarioID = :usuario AND NombreAccion = 'LOGIN'
                  AND TablaAfectada = 'WorkOS.Sesiones' AND Resultado = 'Exitoso'
                  AND IdSesion = :sesion
                ORDER BY AuditoriaID
            ), Ingresos AS (
                SELECT AuditoriaID, FechaHoraUTC FROM Auditoria.Auditoria
                WHERE UsuarioID = :usuario AND NombreAccion = 'LOGIN'
                  AND TablaAfectada = 'WorkOS.Sesiones' AND Resultado = 'Exitoso'
                  AND FechaHoraUTC IS NOT NULL
                UNION ALL
                SELECT AuditoriaID, FechaHoraUTC FROM Auditoria.AuditoriaArchivo
                WHERE UsuarioID = :usuario AND NombreAccion = 'LOGIN'
                  AND TablaAfectada = 'WorkOS.Sesiones' AND Resultado = 'Exitoso'
                  AND FechaHoraUTC IS NOT NULL
            )
            SELECT TOP (1) i.FechaHoraUTC FROM Ingresos i
            JOIN Actual a ON i.AuditoriaID < a.AuditoriaID
            ORDER BY i.AuditoriaID DESC
        """),
        {"usuario": usuario, "sesion": sesion},
    )
    return ingreso.replace(tzinfo=UTC) if isinstance(ingreso, datetime) else None


def fecha(valor: object) -> datetime | None:
    return valor if isinstance(valor, datetime) else None
