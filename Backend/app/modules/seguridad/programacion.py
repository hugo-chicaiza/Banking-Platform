"""Trabajo invocable por entidad. El inventario externo solo contiene referencias, nunca credenciales."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app.core.database.entidad import id_actual
from app.core.security.auth import normalizar_roles
from app.modules.seguridad.certificacion import PersonaCampana, _resolver_jefaturas


class Tecnica(BaseModel):
    tipo: Literal["Sistema", "Aplicacion"]
    referencia: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    acceso: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    responsable: int = Field(gt=0)


class Inventario(BaseModel):
    jefes: dict[int, int] = Field(default_factory=dict)
    terceros: set[int] = Field(default_factory=set)
    tecnicas: list[Tecnica] = Field(default_factory=list)


def generar(conn: Connection, inventario: Inventario) -> dict[str, int]:
    e = id_actual()
    hoy = (datetime.now(UTC) - timedelta(hours=5)).date()
    inicio = hoy.replace(day=1, month=1 + 3 * ((hoy.month - 1) // 3))
    p = {"e": e, "inicio": inicio, "hoy": hoy}
    vigentes = {
        i: normalizar_roles((rs or "").split(","), None)
        for i, rs in conn.execute(
            text("""
       SELECT UsuarioID,RolesWorkOS FROM Organizacion.Usuarios WITH(UPDLOCK,HOLDLOCK)
       WHERE IdEntidad=:e AND Estado='Activo' AND KeyUsuario IS NOT NULL AND KeyUsuario<>'sys' AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>SYSUTCDATETIME()) AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<=SYSUTCDATETIME())"""),
            p,
        )
    }
    personas = [
        PersonaCampana(usuario_id=i, responsable_id=inventario.jefes.get(i))
        for i, rs in vigentes.items()
        if rs
    ]
    jefes = _resolver_jefaturas(conn, e, personas, vigentes)
    filas = {
        (
            ("Tercero" if i in inventario.terceros else "Personal"),
            str(i),
            r,
            jefes[i],
            i,
        )
        for i, roles in vigentes.items()
        for r in roles
    }
    filas.update(
        (t.tipo, t.referencia, t.acceso, t.responsable, None)
        for t in inventario.tecnicas
    )
    if any(f[3] == f[4] or not vigentes.get(f[3]) for f in filas):
        raise ValueError("Responsable inactivo")
    previas = set(
        conn.execute(
            text("""
      SELECT a.TipoCuenta,a.ReferenciaCuenta,a.CodigoAcceso,a.ResponsableID,a.UsuarioID
      FROM Seguridad.CampanaCertificacion c WITH(UPDLOCK,HOLDLOCK)
      JOIN Seguridad.AccesoPorCertificar a ON a.IdEntidad=c.IdEntidad AND a.IdCampana=c.IdCampana
      WHERE c.IdEntidad=:e AND c.PeriodoDesde>=:inicio AND (a.Decision='Confirmar'
      OR (a.Decision IS NULL AND c.VenceUTC>SYSUTCDATETIME()))"""),
            p,
        )
    )
    nuevas = filas - previas
    vencidas = conn.scalar(
        text("""SELECT COUNT(*) FROM Seguridad.CampanaCertificacion
      WHERE IdEntidad=:e AND VenceUTC<=SYSUTCDATETIME() AND CerradaUTC IS NULL"""),
        p,
    )
    if nuevas:
        cid = conn.scalar(
            text("""SELECT IdCampana FROM Seguridad.CampanaCertificacion WITH(UPDLOCK,HOLDLOCK)
          WHERE IdEntidad=:e AND PeriodoDesde=:inicio AND PeriodoHasta=:hoy AND CerradaUTC IS NULL"""),
            p,
        )
        if not cid:
            cid = conn.scalar(
                text("""INSERT Seguridad.CampanaCertificacion(IdEntidad,PeriodoDesde,PeriodoHasta,VenceUTC)
            OUTPUT inserted.IdCampana VALUES(:e,:inicio,:hoy,DATEADD(day,14,SYSUTCDATETIME()))"""),
                p,
            )
        conn.execute(
            text("""INSERT Seguridad.AccesoPorCertificar
            (IdEntidad,IdCampana,TipoCuenta,ReferenciaCuenta,CodigoAcceso,ResponsableID,UsuarioID)
            VALUES(:e,:cid,:tipo,:ref,:codigo,:responsable,:uid)"""),
            [
                {
                    "e": e,
                    "cid": cid,
                    "tipo": t,
                    "ref": ref,
                    "codigo": r,
                    "responsable": j,
                    "uid": i,
                }
                for t, ref, r, j, i in nuevas
            ],
        )
    return {"nuevos": len(nuevas), "vencidas": int(vencidas or 0)}
