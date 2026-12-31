"""Bandeja de Seguridad. Las firmas quedan asociadas a la versión y al cambio exacto."""

import json
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario, normalizar_roles
from app.modules.seguridad import certificacion, politicas
from app.modules.seguridad.funciones_schemas import CambiosFunciones


def criticos(conn: Connection) -> set[str]:
    return set(
        conn.execute(
            text("SELECT Rol FROM Seguridad.RolCritico WHERE IdEntidad=:e"),
            {"e": id_actual()},
        ).scalars()
    )


def afectados(
    conn: Connection, roles: set[str], concede: bool
) -> tuple[list[int], list[int]]:
    e = id_actual()
    personas = {
        i: normalizar_roles((rs or "").split(","), None)
        for i, rs in conn.execute(
            text(
                "SELECT UsuarioID,RolesWorkOS FROM Organizacion.Usuarios WHERE IdEntidad=:e AND Estado='Activo'"
            ),
            {"e": e},
        )
    }
    equipo = {i: rs for i, rs in personas.items() if roles.intersection(rs)}
    jefes = set()
    if equipo and concede:
        jefes = set(
            certificacion._resolver_jefaturas(
                conn,
                e,
                [certificacion.PersonaCampana(usuario_id=i) for i in equipo],
                equipo,
            ).values()
        )
        if jefes.intersection(equipo):
            raise problema(
                409,
                "JEFATURA_AFECTADA",
                "Hay que separar al responsable del perfil afectado.",
            )
    return sorted(equipo), sorted(jefes)


def revisar(
    conn: Connection,
    datos: CambiosFunciones,
    actor: int,
    anteriores,
    nuevas,
    revision: int | None,
) -> int | None:
    from app.modules.seguridad.funciones import permitido

    roles = {c.rol for c in datos.cambios} & criticos(conn)
    if not roles and revision is None:
        return None
    if roles != {c.rol for c in datos.cambios}:
        raise problema(
            422,
            "CAMBIO_MIXTO",
            "Guarde por separado los roles críticos y los ordinarios.",
        )
    concede = any(
        c.rol in roles
        and permitido(nuevas, c.funcion, c.rol)
        and not permitido(anteriores, c.funcion, c.rol)
        for c in datos.cambios
    )
    equipo, jefes = afectados(conn, roles, concede)
    p = {
        "e": id_actual(),
        "a": actor,
        "d": datos.model_dump_json(),
        "j": json.dumps(jefes),
        "b": json.dumps(equipo),
        "i": revision,
    }
    if revision is None:
        if actor in jefes:
            raise problema(403, "PROPONENTE_JEFE", "Se requiere otro proponente.")
        i = conn.execute(
            text("""INSERT Seguridad.RevisionCritica(IdEntidad,Proponente,Datos,Jefes,Afectados)
          OUTPUT inserted.Id VALUES(:e,:a,:d,:j,:b)"""),
            p,
        ).scalar_one()
        politicas.registrar(
            conn, actor, f"Aviso a seguridad: cambio crítico pendiente {i}"
        )
        return int(i)
    fila = conn.execute(
        text("""SELECT Proponente,Datos,Jefes,Afectados,Firmas FROM Seguridad.RevisionCritica WITH(UPDLOCK,HOLDLOCK)
      WHERE IdEntidad=:e AND Id=:i AND Estado='Pendiente'"""),
        p,
    ).first()
    if (
        not fila
        or not roles
        or fila.Datos != p["d"]
        or fila.Jefes != p["j"]
        or fila.Afectados != p["b"]
    ):
        raise problema(
            409, "REVISION_OBSOLETA", "El cambio o los beneficiarios ya no coinciden."
        )
    if actor in [fila.Proponente, *equipo, *jefes] or set(
        json.loads(fila.Firmas)
    ) != set(jefes):
        raise problema(
            403,
            "FIRMA_INVALIDA",
            "Faltan firmas independientes o el aprobador participa en el cambio.",
        )
    conn.execute(
        text(
            "UPDATE Seguridad.RevisionCritica SET Estado='Aprobada',Seguridad=:a WHERE IdEntidad=:e AND Id=:i"
        ),
        p,
    )
    politicas.registrar(conn, actor, f"Firma de seguridad {revision}")
    return None


def pendientes(conn: Connection, actor: int, admin: bool) -> list[dict[str, Any]]:
    filas = conn.execute(
        text(
            "SELECT Id,Datos,Jefes,Firmas,Proponente,Afectados FROM Seguridad.RevisionCritica WHERE IdEntidad=:e AND Estado='Pendiente' ORDER BY Id"
        ),
        {"e": id_actual()},
    )
    resultado = []
    for f in filas:
        jefes = json.loads(f.Jefes)
        if not admin and actor not in jefes:
            continue
        faltan = set(jefes) - set(json.loads(f.Firmas))
        puede = actor not in [f.Proponente, *json.loads(f.Afectados)] and (
            actor in faltan or (not faltan and admin and actor not in jefes)
        )
        resultado.append(
            {
                "id": f.Id,
                "datos": json.loads(f.Datos),
                "proponente": f.Proponente,
                "faltan": len(faltan),
                "puede": puede,
            }
        )
    return resultado


def decidir(
    conn: Connection, usuario: Usuario, actor: int, i: int, aprobar: bool, ip: str
) -> None:
    from app.modules.seguridad import funciones, segregacion

    if not segregacion.activa():
        raise problema(409, "POLITICA_INACTIVA", "La política no está activa.")
    p = {"e": id_actual(), "a": actor, "i": i}
    with conn.begin():
        fila = conn.execute(
            text("""SELECT Proponente,Datos,Jefes,Afectados,Firmas FROM Seguridad.RevisionCritica WITH(UPDLOCK,HOLDLOCK)
          WHERE IdEntidad=:e AND Id=:i AND Estado='Pendiente'"""),
            p,
        ).first()
        if not fila or actor in [
            fila.Proponente,
            *json.loads(fila.Afectados),
            *json.loads(fila.Firmas),
        ]:
            raise problema(
                403, "FIRMA_INVALIDA", "Se necesita una persona independiente."
            )
        jefe = actor in json.loads(fila.Jefes) and "SUPERVISOR" in usuario.roles
        if not jefe and "ADMIN" not in usuario.roles:
            raise problema(403, "FIRMA_INVALIDA", "No corresponde firmar.")
        if not aprobar:
            conn.execute(
                text(
                    "UPDATE Seguridad.RevisionCritica SET Estado='Rechazada' WHERE IdEntidad=:e AND Id=:i"
                ),
                p,
            )
            politicas.registrar(conn, actor, f"Rechazo {i}")
            return
        if jefe:
            conn.execute(
                text(
                    "UPDATE Seguridad.RevisionCritica SET Firmas=JSON_MODIFY(Firmas,'append $',CAST(:a AS int)) WHERE IdEntidad=:e AND Id=:i"
                ),
                p,
            )
            politicas.registrar(conn, actor, f"Firma jefatura {i}")
            return
        datos = CambiosFunciones.model_validate_json(fila.Datos)
    funciones.guardar(conn, datos, usuario, actor, ip, revision_id=i)
