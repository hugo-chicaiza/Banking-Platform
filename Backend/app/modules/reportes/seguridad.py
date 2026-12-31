"""Fuentes por entidad para vista y exportación de control de accesos."""

from collections import Counter
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, text

from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario, normalizar_roles
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar
from app.modules.seguridad import funciones, segregacion


def perfil(roles, ajustes, pares, excesos):
    por_rol = {r: funciones.habilitadas_por_roles(ajustes, [r]) for r in roles}
    efectivos = funciones.habilitadas_por_roles(ajustes, roles)
    cuenta = Counter(p for permisos in por_rol.values() for p in permisos)
    incompatibles = {p for a, b in pares if {a, b} <= efectivos for p in (a, b)}
    for rol in roles:
        for permiso in sorted(efectivos):
            if not funciones.permitido(ajustes, permiso, rol):
                continue
            motivos = []
            if permiso in incompatibles:
                motivos.append("Incompatible")
            if cuenta[permiso] > 1:
                motivos.append("Duplicado")
            if not funciones.permitido({}, permiso, rol):
                motivos.append("Sobre referencia")
            if rol == "ADMIN":
                motivos.append("Administración privilegiada")
            if motivos or not excesos:
                yield rol, permiso, ", ".join(motivos) if excesos else "Vigente"


def permisos(excesos: bool):
    def leer(
        conn: Connection, filtros: dict[str, Any], usuario: Usuario
    ) -> list[dict[str, Any]]:
        ajustes = funciones._leer(conn) if funciones.activa() else {}
        pares = segregacion._pares(conn) if excesos else []
        filas = conn.execute(
            text("""SELECT UsuarioID,RolesWorkOS FROM Organizacion.Usuarios
           WHERE IdEntidad=:e AND Estado='Activo' ORDER BY UsuarioID"""),
            {"e": id_actual()},
        )
        return [
            {"usuario": str(uid), "rol": r, "permiso": p, "motivo": m}
            for uid, rs in filas
            for r, p, m in perfil(
                normalizar_roles((rs or "").split(","), None), ajustes, pares, excesos
            )
        ]

    return leer


def accesos(fallos: bool):
    def leer(
        conn: Connection, filtros: dict[str, Any], usuario: Usuario
    ) -> list[dict[str, Any]]:
        filas = conn.execute(
            text("""
        SELECT AuditoriaID, UsuarioID, COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora) localHora, Resultado
        FROM Auditoria.vw_Bitacora WHERE CONVERT(int,SESSION_CONTEXT(N'IdEntidad'))=:e AND NombreAccion='LOGIN'
        AND COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora)>=:desde
        AND COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora)<:fin
        AND ((:fallo=1 AND Resultado='Fallido' AND Descripcion='SEG-011 password')
        OR (:fallo=0 AND Resultado='Exitoso' AND DATEPART(hour,COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora)) NOT BETWEEN 8 AND 17))
        ORDER BY localHora,AuditoriaID"""),
            {
                "e": id_actual(),
                "desde": filtros["desde"],
                "fin": filtros["hasta"] + timedelta(days=1),
                "fallo": int(fallos),
            },
        )
        return [
            {
                "evento": str(i),
                "usuario": str(u or "Sin identificar"),
                "fecha": h.isoformat(),
                "resultado": r,
            }
            for i, u, h, r in filas
        ]

    return leer


def seguimiento(codigo: str):
    """Vistas de revisión. El motor conserva ejecutor, periodo y correlación en Reportes.Ejecucion."""

    def leer(
        conn: Connection, filtros: dict[str, Any], usuario: Usuario
    ) -> list[dict[str, Any]]:
        p = {
            "e": id_actual(),
            "desde": filtros["desde"],
            "fin": filtros["hasta"] + timedelta(days=1),
            "codigo": codigo,
        }
        if codigo == "SEG-05":
            sql = text("""SELECT UsuarioID,DATEADD(hour,-5,CreadoUTC),Tipo,'Bloqueado'
            FROM Seguridad.EventoPersonal WHERE IdEntidad=:e AND Tipo='Bloqueo'
              AND CreadoUTC>=DATEADD(hour,5,CONVERT(datetime2,:desde)) AND CreadoUTC<DATEADD(hour,5,CONVERT(datetime2,:fin))
            ORDER BY CreadoUTC,UsuarioID""")
        else:
            sql = text("""SELECT UsuarioID,COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora),
                COALESCE(CodigoEvento,NombreAccion),Resultado FROM Auditoria.vw_Bitacora
                WHERE CONVERT(int,SESSION_CONTEXT(N'IdEntidad'))=:e
                AND COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora)>=:desde
                AND COALESCE(DATEADD(hour,-5,FechaHoraUTC),FechaHora)<:fin
                AND ((:codigo='SEG-06' AND NombreAccion='LOGIN') OR
                     (:codigo='SEG-07' AND CONCAT(',',RolesWorkOS,',') LIKE '%,ADMIN,%'))
                ORDER BY AuditoriaID""")
        return [
            {
                "evento": evento,
                "usuario": str(uid or "Sin identificar"),
                "fecha": fecha.isoformat(),
                "resultado": resultado,
            }
            for uid, fecha, evento, resultado in conn.execute(sql, p)
        ]

    return leer


for codigo, fuente in (
    ("SEG-01", permisos(True)),
    ("SEG-02", permisos(False)),
    ("SEG-03", accesos(False)),
    ("SEG-04", accesos(True)),
    ("SEG-05", seguimiento("SEG-05")),
    ("SEG-06", seguimiento("SEG-06")),
    ("SEG-07", seguimiento("SEG-07")),
):
    historico = codigo not in ("SEG-01", "SEG-02")
    campos = (
        ("evento", "usuario", "fecha", "resultado")
        if historico
        else ("usuario", "rol", "permiso", "motivo")
    )
    registrar(
        Definicion(
            codigo=codigo,
            base="seguridad",
            sql="",
            fuente=fuente,
            columnas=tuple(Columna(k, k.capitalize(), "texto") for k in campos),
            orden=(campos[0],),
            filtros=(
                Filtro("desde", "Desde", "fecha", True),
                Filtro("hasta", "Hasta", "fecha", True),
            )
            if historico
            else (),
            filtro_desde="desde" if historico else None,
            filtro_hasta="hasta" if historico else None,
        )
    )
