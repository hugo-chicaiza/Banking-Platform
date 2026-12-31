"""Controles adicionales del catálogo de funciones. Solo se leen en la entidad activa."""

from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.security.auth import Rol, Usuario
from app.modules.seguridad.funciones_catalogo import POR_ID
from app.modules.seguridad.funciones_schemas import Motivo


class Regla(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tipo: Literal["Par", "Horario", "Campo", "Critico"]
    rol: Rol
    permiso: str = Field(max_length=100)
    otro: str = Field(default="", max_length=100)
    dia: int = Field(default=1, ge=1, le=7)
    desde: time = time(8)
    hasta: time = time(18)
    ver: bool = True
    editar: bool = False
    motivo: Motivo
    retirar: bool = False


def registrar(conn: Connection, actor: int, detalle: str) -> None:
    audit.registrar_en_transaccion(
        conn,
        audit.EventoAuditoria(
            accion="CONFIGURAR_FUNCION",
            tabla="Seguridad.AccesoFuncionRol",
            id_registro=str(actor),
            resultado="Exitoso",
            usuario=actor,
            ip=None,
            descripcion=detalle,
        ),
    )


def cambiar(conn: Connection, r: Regla, actor: int) -> None:
    import re

    from app.modules.auth.service import _serializar_cambios_administrativos

    _serializar_cambios_administrativos(conn)
    if r.tipo != "Critico" and r.permiso not in POR_ID:
        raise problema(422, "FUNCION_DESCONOCIDA", "Elija una función del catálogo.")
    p = {
        "e": id_actual(),
        "r": r.rol,
        "a": r.permiso,
        "b": r.otro,
        "m": r.motivo,
        "d": r.dia,
        "h": r.desde,
        "f": r.hasta,
        "v": r.ver,
        "x": r.editar,
    }
    if r.tipo == "Par":
        if r.otro not in POR_ID or r.otro == r.permiso:
            raise problema(422, "PAR_INVALIDO", "Elija dos funciones distintas.")
        p["a"], p["b"] = sorted([r.permiso, r.otro])
        conn.execute(
            text(
                "DELETE Seguridad.PermisoIncompatible WHERE IdEntidad=:e AND PermisoA=:a AND PermisoB=:b"
            ),
            p,
        )
        if not r.retirar:
            conn.execute(
                text(
                    "INSERT Seguridad.PermisoIncompatible(IdEntidad,PermisoA,PermisoB,Motivo) VALUES(:e,:a,:b,:m)"
                ),
                p,
            )
    elif r.tipo == "Critico":
        if r.retirar:
            raise problema(
                409,
                "CRITICO_PROTEGIDO",
                "La desclasificación requiere revisión institucional.",
            )
        conn.execute(
            text("INSERT Seguridad.RolCritico(IdEntidad,Rol,Motivo) VALUES(:e,:r,:m)"),
            p,
        )
    else:
        if conn.scalar(
            text(
                "SELECT COUNT(*) FROM Seguridad.RolCritico WHERE IdEntidad=:e AND Rol=:r"
            ),
            p,
        ):
            raise problema(
                409,
                "CRITICO_PROTEGIDO",
                "La política de este rol requiere revisión independiente.",
            )
        if r.tipo == "Horario":
            if r.desde >= r.hasta:
                raise problema(
                    422, "HORARIO_INVALIDO", "El intervalo debe ser creciente."
                )
            conn.execute(
                text(
                    "DELETE Seguridad.HorarioRolPermiso WHERE IdEntidad=:e AND Rol=:r AND Permiso=:a AND DiaSemana=:d AND HoraDesde=:h"
                ),
                p,
            )
            if not r.retirar:
                conn.execute(
                    text(
                        "INSERT Seguridad.HorarioRolPermiso(IdEntidad,Rol,Permiso,DiaSemana,HoraDesde,HoraHasta) VALUES(:e,:r,:a,:d,:h,:f)"
                    ),
                    p,
                )
        else:
            if not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,99}", r.otro) or (
                r.editar and not r.ver
            ):
                raise problema(422, "CAMPO_INVALIDO", "Revise el campo y sus permisos.")
            conn.execute(
                text(
                    "DELETE Seguridad.PermisoCampoRol WHERE IdEntidad=:e AND Rol=:r AND Recurso=:a AND Campo=:b"
                ),
                p,
            )
            if not r.retirar:
                conn.execute(
                    text(
                        "INSERT Seguridad.PermisoCampoRol(IdEntidad,Rol,Recurso,Campo,PuedeVer,PuedeEditar) VALUES(:e,:r,:a,:b,:v,:x)"
                    ),
                    p,
                )
    registrar(conn, actor, r.model_dump_json()[:900])


def listar(conn: Connection) -> dict[str, list[dict[str, Any]]]:
    return {
        k: [dict(f) for f in conn.execute(text(sql), {"e": id_actual()}).mappings()]
        for k, sql in {
            "Par": "SELECT PermisoA,PermisoB,Motivo FROM Seguridad.PermisoIncompatible WHERE IdEntidad=:e",
            "Critico": "SELECT Rol,Motivo FROM Seguridad.RolCritico WHERE IdEntidad=:e",
            "Horario": "SELECT Rol,Permiso,DiaSemana,HoraDesde,HoraHasta FROM Seguridad.HorarioRolPermiso WHERE IdEntidad=:e",
            "Campo": "SELECT Rol,Recurso,Campo,PuedeVer,PuedeEditar FROM Seguridad.PermisoCampoRol WHERE IdEntidad=:e",
        }.items()
    }


def campos(datos: Any, nombres: set[str], *, ocultar: bool = False) -> bool:
    if isinstance(datos, list):
        resultado = False
        for item in datos:
            resultado = campos(item, nombres, ocultar=ocultar) or resultado
        return resultado
    if not isinstance(datos, dict):
        return False
    encontrado = False
    for k, v in datos.items():
        if k.replace("_", "").lower() in nombres:
            encontrado = True
            if ocultar:
                datos[k] = None
        elif campos(v, nombres, ocultar=ocultar):
            encontrado = True
    return encontrado


def aplicar(conn: Connection, request: Any, usuario: Usuario, funcion: str) -> None:
    if "ADMIN" in usuario.roles:
        return
    p = {"e": id_actual(), "a": funcion}
    ahora = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=5)
    horarios = [
        (d, h, f)
        for r, d, h, f in conn.execute(
            text(
                "SELECT Rol,DiaSemana,HoraDesde,HoraHasta FROM Seguridad.HorarioRolPermiso WHERE IdEntidad=:e AND Permiso=:a"
            ),
            p,
        )
        if r in usuario.roles
    ]
    if horarios and not any(
        d == ahora.isoweekday() and h <= ahora.time() < f for d, h, f in horarios
    ):
        raise problema(
            403, "FUERA_HORARIO", "La función está fuera del horario autorizado."
        )
    reglas = [
        (c.replace("_", "").lower(), v, x)
        for r, c, v, x in conn.execute(
            text(
                "SELECT Rol,Campo,PuedeVer,PuedeEditar FROM Seguridad.PermisoCampoRol WHERE IdEntidad=:e AND Recurso=:a"
            ),
            p,
        )
        if r in usuario.roles
    ]
    bloqueados = {c for c, v, x in reglas if not x}
    if (
        bloqueados
        and request.method in ("POST", "PUT", "PATCH")
        and (not hasattr(request, "_json") or campos(request._json, bloqueados))
    ):
        raise problema(
            403, "CAMPO_RESTRINGIDO", "La operación incluye campos protegidos."
        )
    request.state.campos_ocultos = {c for c, v, x in reglas if not v}
