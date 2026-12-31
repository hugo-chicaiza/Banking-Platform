"""Campañas de certificación y evidencia de confirmación de accesos del personal."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.security.auth import Usuario, normalizar_roles
from app.modules.auth import agencias_repository, retiro_certificacion

Id = Annotated[int, Field(strict=True, gt=0, le=2147483647)]


class PersonaCampana(CamelModel):
    model_config = ConfigDict(extra="forbid")
    usuario_id: Id
    responsable_id: Id | None = None


class CampanaEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    periodo_desde: date
    periodo_hasta: date
    vence_utc: AwareDatetime
    personas: list[PersonaCampana] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validar_periodo_y_equipo(self) -> Self:
        if self.periodo_hasta < self.periodo_desde:
            raise ValueError("El final del período precede al inicio.")
        if len({p.usuario_id for p in self.personas}) != len(self.personas):
            raise ValueError("Cada persona debe aparecer una sola vez en la campaña.")
        if any(p.usuario_id == p.responsable_id for p in self.personas):
            raise ValueError("La persona responsable debe ser distinta de la revisada.")
        return self


class CampanaCreada(CamelModel):
    id_campana: int
    total_accesos: int


class ConfirmacionEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    comentario: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class AccesoVista(CamelModel):
    id_acceso: int
    usuario_id: int | None
    nombre: str
    codigo_acceso: str
    ultimo_acceso: datetime | None
    agencias: list[str]
    decision: Literal["Confirmar", "Retirar"] | None
    comentario: str | None
    decidido_por: int | None
    fecha_decision_utc: AwareDatetime | None


class EquipoCampana(CamelModel):
    id_campana: int
    vence_utc: AwareDatetime
    cerrada_utc: AwareDatetime | None
    accesos: list[AccesoVista]


class CampanaAsignada(CamelModel):
    id_campana: int
    periodo_desde: date
    periodo_hasta: date
    vence_utc: AwareDatetime
    cerrada_utc: AwareDatetime | None
    total: int
    decididos: int


class Confirmacion(CamelModel):
    id_acceso: int
    decidido_por: int
    fecha_decision_utc: AwareDatetime


_PERSONAS_ACTIVAS = text("""
    SELECT UsuarioID AS usuario_id, RolesWorkOS AS roles
    FROM Organizacion.Usuarios WITH (UPDLOCK, HOLDLOCK)
    WHERE IdEntidad=:entidad AND UsuarioID IN :ids AND Estado='Activo'
      AND KeyUsuario IS NOT NULL AND KeyUsuario <> 'sys'
""").bindparams(bindparam("ids", expanding=True))

_MI_EQUIPO = text("""
    SELECT c.VenceUTC AS vence_utc, c.CerradaUTC AS cerrada_utc,
           a.IdAcceso AS id_acceso, a.UsuarioID AS usuario_id, a.CodigoAcceso AS codigo_acceso,
           CASE WHEN a.UsuarioID IS NULL THEN CONCAT(a.TipoCuenta,' ',a.ReferenciaCuenta) ELSE RTRIM(CONCAT(u.Nombres,' ',u.Apellidos)) END AS nombre, u.UltimoAcceso AS ultimo_acceso,
           a.Decision AS decision, a.Comentario AS comentario,
           a.DecididoPor AS decidido_por, a.FechaDecisionUTC AS fecha_decision_utc
    FROM Seguridad.CampanaCertificacion c
    JOIN Seguridad.AccesoPorCertificar a ON a.IdEntidad=c.IdEntidad AND a.IdCampana=c.IdCampana
    LEFT JOIN Organizacion.Usuarios u ON u.IdEntidad=a.IdEntidad AND u.UsuarioID=a.UsuarioID
    WHERE c.IdEntidad=:entidad AND c.IdCampana=:campana AND a.ResponsableID=:actor
      AND (a.UsuarioID IS NULL OR a.UsuarioID <> :actor)
    ORDER BY a.IdAcceso
""")


def _exigir_esquema(conn: Connection) -> None:
    disponible = conn.scalar(
        text("""
        SELECT 1
        WHERE OBJECT_ID(N'Seguridad.CampanaCertificacion', N'U') IS NOT NULL
          AND OBJECT_ID(N'Seguridad.AccesoPorCertificar', N'U') IS NOT NULL
    """)
    )
    if disponible != 1:
        raise problema(
            503,
            "CERTIFICACION_NO_DISPONIBLE",
            "La certificación aún no está disponible en este entorno.",
        )


def _resolver_jefaturas(
    conn: Connection,
    entidad: int,
    personas: list[PersonaCampana],
    roles_por_persona: dict[int, tuple[str, ...]],
) -> dict[int, int]:
    responsables = {
        p.usuario_id: p.responsable_id for p in personas if p.responsable_id is not None
    }
    por_resolver = [p.usuario_id for p in personas if p.responsable_id is None]
    if not por_resolver:
        return responsables

    agencias = {
        a["id_agencia"]: a["tipo_agencia"]
        for a in agencias_repository.agencias(conn)
        if a["estado"] == "A"
    }
    matrices = [agencia for agencia, tipo in agencias.items() if tipo == "Matriz"]
    matriz = matrices[0] if len(matrices) == 1 else None
    por_agencia: dict[str, list[int]] = {}
    for persona in por_resolver:
        agencia = (
            matriz
            if "SUPERVISOR" in roles_por_persona[persona]
            else agencias_repository.principal_institucional(conn, persona)
        )
        candidatos = []
        if agencia is not None and agencia in agencias:
            if agencia not in por_agencia:
                por_agencia[agencia] = agencias_repository.supervisores_vigentes(
                    conn, entidad, agencia, solo_principal=agencias[agencia] == "Matriz"
                )
            candidatos = [i for i in por_agencia[agencia] if i != persona]
        if len(candidatos) != 1:
            raise problema(
                422,
                "CERTIFICACION_RESPONSABLE_REQUERIDO",
                "Indique un responsable cuando la jefatura no sea única o no esté disponible.",
            )
        responsables[persona] = candidatos[0]
    return responsables


def _evento(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    ip: str,
    accion: str,
    tabla: str,
    id_: int,
    *,
    cambios: dict[str, str | int] | None = None,
) -> None:
    audit.registrar_en_transaccion(
        conn,
        audit.EventoAuditoria(
            accion=accion,
            tabla=tabla,
            id_registro=str(id_),
            resultado="Exitoso",
            usuario=actor,
            ip=ip,
            descripcion="Certificación de accesos",
            sujeto=usuario.id_usuario,
            roles=usuario.roles_texto(),
            sesion=usuario.id_sesion,
            cambios=cambios,
        ),
    )


def crear(
    conn: Connection, datos: CampanaEntrada, usuario: Usuario, actor: int, ip: str
) -> CampanaCreada:
    entidad = id_actual()
    vence = datos.vence_utc.astimezone(UTC)
    if vence <= datetime.now(UTC):
        raise problema(
            422, "VENCIMIENTO_CAMPANA_INVALIDO", "Indique un vencimiento futuro."
        )
    ids = sorted(
        {
            i
            for p in datos.personas
            for i in (p.usuario_id, p.responsable_id)
            if i is not None
        }
    )
    with conn.begin():
        _exigir_esquema(conn)
        periodo = {
            "entidad": entidad,
            "desde": datos.periodo_desde,
            "hasta": datos.periodo_hasta,
        }
        abierta = conn.scalar(
            text("""
                SELECT IdCampana FROM Seguridad.CampanaCertificacion WITH (UPDLOCK, HOLDLOCK)
                WHERE IdEntidad=:entidad AND PeriodoDesde=:desde AND PeriodoHasta=:hasta
                  AND CerradaUTC IS NULL
            """),
            periodo,
        )
        if abierta is not None:
            raise problema(
                409, "CAMPANA_YA_ABIERTA", "Ya hay una campaña abierta en ese período."
            )
        vigentes = {
            id_usuario: roles
            for id_usuario, roles in conn.execute(
                _PERSONAS_ACTIVAS, {"entidad": entidad, "ids": ids}
            )
        }
        if set(vigentes) != set(ids):
            raise problema(
                422,
                "EQUIPO_NO_DISPONIBLE",
                "Revise los usuarios activos de su cooperativa.",
            )

        roles_por_persona: dict[int, tuple[str, ...]] = {}
        for p in datos.personas:
            roles = normalizar_roles((vigentes[p.usuario_id] or "").split(","), None)
            if not roles:
                raise problema(
                    422, "PERSONA_SIN_ROLES", "Cada persona debe tener roles vigentes."
                )
            roles_por_persona[p.usuario_id] = roles
        responsables = _resolver_jefaturas(
            conn, entidad, datos.personas, roles_por_persona
        )

        campana = conn.execute(
            text("""
                INSERT Seguridad.CampanaCertificacion (IdEntidad, PeriodoDesde, PeriodoHasta, VenceUTC)
                OUTPUT inserted.IdCampana
                VALUES (:entidad, :desde, :hasta, :vence)
            """),
            {**periodo, "vence": vence.replace(tzinfo=None)},
        ).scalar_one()
        conn.execute(
            text("""
                INSERT Seguridad.AccesoPorCertificar
                  (IdEntidad, IdCampana, TipoCuenta, ReferenciaCuenta, UsuarioID, CodigoAcceso, ResponsableID)
                VALUES (:entidad, :campana, 'Personal', :referencia, :usuario, :rol, :responsable)
            """),
            [
                {
                    "entidad": entidad,
                    "campana": campana,
                    "referencia": str(persona),
                    "usuario": persona,
                    "rol": rol,
                    "responsable": responsables[persona],
                }
                for persona, roles in roles_por_persona.items()
                for rol in roles
            ],
        )
        _evento(
            conn,
            usuario,
            actor,
            ip,
            "SEG_CERTIFICACION_CREADA",
            "Seguridad.CampanaCertificacion",
            campana,
        )
    return CampanaCreada(
        id_campana=campana,
        total_accesos=sum(len(roles) for roles in roles_por_persona.values()),
    )


def _no_encontrada() -> Exception:
    return problema(
        404,
        "CERTIFICACION_NO_ENCONTRADA",
        "La certificación no está asignada a su usuario.",
    )


def _utc(valor: datetime | None) -> datetime | None:
    return valor.replace(tzinfo=UTC) if valor else None


def listar(conn: Connection, actor: int) -> list[CampanaAsignada]:
    _exigir_esquema(conn)
    filas = conn.execute(
        text("""
            SELECT c.IdCampana AS id_campana, c.PeriodoDesde AS periodo_desde,
                   c.PeriodoHasta AS periodo_hasta, c.VenceUTC AS vence_utc,
                   c.CerradaUTC AS cerrada_utc, COUNT(*) AS total,
                   COUNT(a.Decision) AS decididos
            FROM Seguridad.CampanaCertificacion c
            JOIN Seguridad.AccesoPorCertificar a ON a.IdEntidad=c.IdEntidad AND a.IdCampana=c.IdCampana
            WHERE c.IdEntidad=:entidad AND a.ResponsableID=:actor AND (a.UsuarioID IS NULL OR a.UsuarioID <> :actor)
            GROUP BY c.IdCampana, c.PeriodoDesde, c.PeriodoHasta, c.VenceUTC, c.CerradaUTC
            ORDER BY c.IdCampana DESC
        """),
        {"entidad": id_actual(), "actor": actor},
    ).mappings()
    return [
        CampanaAsignada.model_validate(
            {
                **fila,
                "vence_utc": _utc(fila["vence_utc"]),
                "cerrada_utc": _utc(fila["cerrada_utc"]),
            }
        )
        for fila in filas
    ]


def consultar(conn: Connection, campana: int, actor: int) -> EquipoCampana:
    _exigir_esquema(conn)
    entidad = id_actual()
    filas = (
        conn.execute(
            _MI_EQUIPO, {"entidad": entidad, "campana": campana, "actor": actor}
        )
        .mappings()
        .all()
    )
    if not filas:
        raise _no_encontrada()
    agencias = {
        id_usuario: agencias_repository.asignaciones(conn, id_usuario)
        for id_usuario in sorted(
            {f["usuario_id"] for f in filas if f["usuario_id"] is not None}
        )
    }
    return EquipoCampana(
        id_campana=campana,
        vence_utc=filas[0]["vence_utc"].replace(tzinfo=UTC),
        cerrada_utc=_utc(filas[0]["cerrada_utc"]),
        accesos=[
            AccesoVista.model_validate(
                {
                    **f,
                    "agencias": agencias.get(f["usuario_id"], []),
                    "fecha_decision_utc": _utc(f["fecha_decision_utc"]),
                }
            )
            for f in filas
        ],
    )


def confirmar(
    conn: Connection,
    campana: int,
    acceso: int,
    datos: ConfirmacionEntrada,
    usuario: Usuario,
    actor: int,
    ip: str,
) -> Confirmacion:
    return _decidir(conn, campana, acceso, datos, usuario, actor, ip)


def retirar(
    conn: Connection,
    coop: Connection,
    campana: int,
    acceso: int,
    datos: ConfirmacionEntrada,
    usuario: Usuario,
    actor: int,
    ip: str,
) -> Confirmacion:
    return _decidir(conn, campana, acceso, datos, usuario, actor, ip, coop=coop)


def _decidir(
    conn: Connection,
    campana: int,
    acceso: int,
    datos: ConfirmacionEntrada,
    usuario: Usuario,
    actor: int,
    ip: str,
    *,
    coop: Connection | None = None,
) -> Confirmacion:
    p = {"entidad": id_actual(), "campana": campana, "acceso": acceso, "actor": actor}
    decision = "Retirar" if coop is not None else "Confirmar"
    with retiro_certificacion.compensar_si_falla() as compensar, conn.begin():
        _exigir_esquema(conn)
        if coop is not None:
            retiro_certificacion.bloquear(conn, coop)
        estado = conn.execute(
            text("""
                SELECT VenceUTC, CerradaUTC FROM Seguridad.CampanaCertificacion WITH (UPDLOCK, HOLDLOCK)
                WHERE IdEntidad=:entidad AND IdCampana=:campana
            """),
            p,
        ).one_or_none()
        if estado is None:
            raise _no_encontrada()
        fila = conn.execute(
            text("""
                SELECT a.Decision, a.Comentario, a.DecididoPor, a.FechaDecisionUTC, a.CodigoAcceso, a.UsuarioID,a.ReferenciaCuenta,
                       u.RolesWorkOS, u.Estado
                FROM Seguridad.AccesoPorCertificar a WITH (UPDLOCK, HOLDLOCK)
                LEFT JOIN Organizacion.Usuarios u WITH (UPDLOCK, HOLDLOCK)
                  ON u.IdEntidad=a.IdEntidad AND u.UsuarioID=a.UsuarioID
                WHERE a.IdEntidad=:entidad AND a.IdCampana=:campana AND a.IdAcceso=:acceso
                  AND a.ResponsableID=:actor AND (a.UsuarioID IS NULL OR a.UsuarioID <> :actor)
            """),
            p,
        ).one_or_none()
        if fila is None:
            raise _no_encontrada()
        if fila.Decision is not None:
            if (
                fila.Decision == decision
                and fila.Comentario == datos.comentario
                and fila.DecididoPor == actor
            ):
                return Confirmacion(
                    id_acceso=acceso,
                    decidido_por=actor,
                    fecha_decision_utc=fila.FechaDecisionUTC.replace(tzinfo=UTC),
                )
            raise problema(
                409, "ACCESO_YA_REVISADO", "El acceso ya tiene una decisión registrada."
            )
        if estado.CerradaUTC or estado.VenceUTC.replace(tzinfo=UTC) <= datetime.now(
            UTC
        ):
            raise problema(
                409, "CAMPANA_NO_VIGENTE", "La campaña está cerrada o vencida."
            )
        roles = normalizar_roles((fila.RolesWorkOS or "").split(","), None)
        if fila.UsuarioID is None:
            if coop is not None:
                raise problema(
                    409,
                    "RETIRO_TECNICO_EXTERNO",
                    "El responsable debe revocar el acceso en el proveedor y verificarlo antes de cerrar.",
                )
        elif fila.Estado != "Activo" or fila.CodigoAcceso not in roles:
            raise problema(
                409, "ACCESO_DESACTUALIZADO", "El acceso cambió. Revise el inventario."
            )
        if coop is not None and fila.UsuarioID is not None:
            retiro_certificacion.aplicar(
                conn, coop, fila.UsuarioID, fila.CodigoAcceso, usuario, compensar
            )
        fecha = conn.execute(
            text("""
                UPDATE Seguridad.AccesoPorCertificar
                   SET Decision=:decision, Comentario=:comentario, DecididoPor=:actor,
                       FechaDecisionUTC=SYSUTCDATETIME()
                OUTPUT inserted.FechaDecisionUTC
                WHERE IdEntidad=:entidad AND IdCampana=:campana AND IdAcceso=:acceso
                  AND ResponsableID=:actor AND (UsuarioID IS NULL OR UsuarioID <> :actor) AND Decision IS NULL
            """),
            {**p, "comentario": datos.comentario, "decision": decision},
        ).scalar_one()
        conn.execute(
            text("""
                UPDATE Seguridad.CampanaCertificacion SET CerradaUTC=SYSUTCDATETIME()
                WHERE IdEntidad=:entidad AND IdCampana=:campana AND CerradaUTC IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM Seguridad.AccesoPorCertificar
                      WHERE IdEntidad=:entidad AND IdCampana=:campana AND Decision IS NULL
                  )
            """),
            p,
        )
        _evento(
            conn,
            usuario,
            actor,
            ip,
            "SEG_ACCESO_RETIRADO" if coop is not None else "SEG_ACCESO_CONFIRMADO",
            "Seguridad.AccesoPorCertificar",
            acceso,
            cambios={
                "usuarioId": fila.UsuarioID
                if fila.UsuarioID is not None
                else fila.ReferenciaCuenta,
                "rol": fila.CodigoAcceso,
                "decision": decision,
            },
        )
    return Confirmacion(
        id_acceso=acceso,
        decidido_por=actor,
        fecha_decision_utc=fecha.replace(tzinfo=UTC),
    )
