"""Autoriza el corte E2-01 con las identidades de la sesión WorkOS."""

import json
from datetime import date, datetime
from functools import lru_cache
from typing import Annotated, Any
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import URL, Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente, obtener_trace_id
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.database.procedimientos import ejecutar_con_salidas
from app.core.security.auth import Usuario, require_permiso
from app.core.security.operador import auditar
from app.modules.aprobaciones import router as cola_api
from app.modules.aprobaciones.contratos import EstadoSolicitud, IdSolicitud
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Operacion
from app.modules.aprobaciones.registro import Plan as Cambio

router = APIRouter(prefix="/cortes-e201", route_class=ProblemDetailsRoute)
Preparador = Annotated[
    Usuario, Depends(require_permiso("con-reclasificacion-preparar"))
]
Aprobador = Annotated[Usuario, Depends(require_permiso("con-reclasificacion-aprobar"))]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    IdCorte: UUID
    FechaCorte: str = Field(min_length=10, max_length=35)
    NumeroAsiento: str = Field(min_length=1, max_length=20)
    IdFechaContable: int = Field(gt=0)
    IdAgencia: str = Field(min_length=3, max_length=3)
    Controles: list[dict[str, Any]] = Field(min_length=1, max_length=1000)
    ConciliacionAhorro: dict[str, Any]


@lru_cache
def motor_corte() -> Engine:
    cfg = get_settings()
    user = cfg.e201_servicio_sql_user.strip()
    password = cfg.e201_servicio_sql_password
    if user.startswith("msi:"):
        try:
            cliente = str(UUID(user[4:]))
        except ValueError:
            cliente = ""
        if (
            not cliente
            or password.get_secret_value()
            or cliente == cfg.azure_client_id.strip().lower()
        ):
            raise problema(
                503, "CORTE_NO_CONFIGURADO", "Identidad de corte inválida o compartida."
            )
        privada = cfg.model_copy(
            update={"db_auth_mode": "managed_identity", "azure_client_id": cliente}
        )
    else:
        if (
            not user
            or not password.get_secret_value()
            or ";" in user
            or user.casefold() in {cfg.cooperativa_db_user.strip().casefold(), "devcat"}
        ):
            raise problema(
                503,
                "CORTE_NO_CONFIGURADO",
                "Falta el principal privado del servicio de corte.",
            )
        privada = cfg.model_copy(
            update={
                "db_auth_mode": "sql",
                "cooperativa_db_user": user,
                "cooperativa_db_password": password,
            }
        )
    url = URL.create(
        "mssql+pyodbc",
        query={"odbc_connect": privada.odbc_connection_string("cooperativa")},
    )
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


CODIGO = "CON-CORTE-E201"
TIPO = "E201.PlanCorte"


class SolicitudCorte(CamelModel):
    id_solicitud: IdSolicitud
    estado: EstadoSolicitud
    requiere_aprobacion: Annotated[
        bool, Field(description="Indica si la solicitud está pendiente.")
    ]
    id_plan: UUID
    hash_plan: str
    version_objetivo: str


class Manifiesto(CamelModel):
    id_plan: UUID
    contenido: str = Field(
        description="Texto exacto del manifiesto financiero congelado."
    )
    hash_plan: str = Field(
        description="SHA-256 del contenido almacenado como nvarchar (UTF-16LE)."
    )
    version_objetivo: str


class Corte:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return str(conn.execute(text("EXEC E201.usp_VersionE008")).scalar_one())

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Cambio:
        return Cambio(contenido, {}, contenido, contenido["versionObjetivo"])

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("Se requiere la decisión completa de E0-08.")


def consumir(conn: Connection, fila: dict[str, Any], datos: dict[str, Any]) -> None:
    if (
        datos["idPlan"] != fila["IdObjetivo"]
        or datos["versionObjetivo"] != fila["VersionObjetivo"]
    ):
        raise problema(409, "PLAN_NO_APROBABLE", "La solicitud no corresponde al plan.")
    try:
        ejecutar_con_salidas(
            conn,
            "EXEC E201.usp_ConsumirE008 ?,?,?,?,?,?,?,?,?,?,?",
            (
                fila["IdOrganizacion"],
                fila["IdSolicitud"],
                fila["IdObjetivo"],
                bytes.fromhex(datos["hashPlan"]),
                bytes.fromhex(fila["VersionObjetivo"]),
                fila["HashContenido"],
                fila["SolicitadoPor"],
                fila["IdInternoSolicitante"],
                fila["ResueltoPor"],
                fila["IdInternoResolutor"],
                fila["FechaResolucion"],
            ),
        )
    except DBAPIError as exc:
        error = str(exc.orig)
        if "(56407)" in error:
            raise problema(
                409,
                "CORTE_OBJETIVO_CAMBIO",
                "El saldo o el catálogo cambió desde la preparación.",
            ) from None
        if any(
            f"({n})" in error
            for n in (
                56315,
                56316,
                56317,
                56318,
                56319,
                56320,
                56321,
                56322,
                56323,
                56401,
                56413,
            )
        ):
            raise problema(
                409, "CORTE_INVALIDO", "El plan o la autorización ya no son válidos."
            ) from None
        raise


def comprobante(conn: Connection, fila: dict[str, Any]) -> bytes | None:
    valor = conn.execute(
        text("EXEC E201.usp_ComprobanteE008 :org,:id"),
        {"org": fila["IdOrganizacion"], "id": fila["IdSolicitud"]},
    ).scalar()
    return None if valor is None else bytes(valor)


OPERACION_CORTE = Operacion(
    CODIGO,
    TIPO,
    "cooperativa",
    frozenset({"CONTADOR"}),
    "con-reclasificacion-aprobar",
    Corte(),
    permiso_ejecucion="con-reclasificacion-preparar",
    roles_aprobacion=frozenset({"CONTADOR"}),
    requiere_permiso_y_rol_aprobacion=True,
    solicitud_directa=False,
    aplicar_diferido=True,
    motor_privado=motor_corte,
    aplicar_con_decision=consumir,
    comprobante=comprobante,
    solicitud_correlacionada=True,
)


class Vinculo:
    def __init__(self, org: str, plan: str):
        self.org = org
        self.plan = plan
        self.estado = EstadoSolicitud.PENDIENTE

    def recuperar(self, conn: Connection) -> int | None:
        fila = conn.execute(
            text("""SELECT IdSolicitud,Estado FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK)
          WHERE IdOrganizacion=:org AND CodigoTransaccion='CON-CORTE-E201' AND IdObjetivo=:plan"""),
            {"org": self.org, "plan": self.plan},
        ).one_or_none()
        if fila is None:
            return None
        self.estado = EstadoSolicitud(fila.Estado)
        return int(fila.IdSolicitud)

    def vincular(self, conn: Connection, id_solicitud: int) -> None:
        # IdObjetivo ya contiene el UUID determinista del manifiesto.
        pass


def operar(
    modo: str,
    usuario: Usuario,
    id_plan: UUID,
    actor: Actor,
    contenido: str | None = None,
    *,
    correlacion: str = "",
    origen: str = "",
) -> Manifiesto:
    try:
        with motor_corte().begin() as conn:
            resultado = ejecutar_con_salidas(
                conn,
                "EXEC E201.usp_PlanWorkOSAuditado ?,?,?,?,?,?,NULL,NULL,?,?,?,?,?",
                (
                    modo,
                    actor.id_interno,
                    actor.sujeto,
                    actor.organizacion,
                    str(id_plan),
                    contenido,
                    correlacion,
                    origen,
                    json.dumps(actor.roles),
                    usuario.agencia(),
                    usuario.id_sesion,
                ),
            )
        return Manifiesto(
            id_plan=id_plan,
            contenido=resultado["Contenido"],
            hash_plan=resultado["HashPlan"],
            version_objetivo=resultado["VersionObjetivo"],
        )
    except DBAPIError as exc:
        if "(56406)" in str(exc.orig):
            raise problema(404, "PLAN_NO_ENCONTRADO", "Plan inexistente.") from None
        if "(56413)" in str(exc.orig):
            raise problema(
                409, "PLAN_NO_APROBABLE", "El plan ya existe con otros datos."
            ) from None
        if "(2812)" in str(exc.orig):
            raise problema(
                503, "CORTE_NO_CONFIGURADO", "Falta instalar el corte E2-01."
            ) from None
        raise


@router.post("", status_code=202)
def preparar(
    datos: Plan,
    usuario: Preparador,
    request: Request,
    actor: cola_api.Actual,
    cola: cola_api.Cola,
) -> SolicitudCorte:
    """Congela el plan institucional y solicita aprobación de otro contador en E0-08."""
    contenido = datos.model_dump(mode="json")
    contenido["Alcance"] = "EFECTIVO_AHORRO"
    try:
        manifiesto = json.dumps(
            contenido, sort_keys=True, ensure_ascii=False, allow_nan=False
        )
    except ValueError:
        raise problema(
            422, "PLAN_INVALIDO", "El manifiesto contiene un monto no finito."
        ) from None
    id_plan = uuid5(NAMESPACE_URL, f"e201/{actor.organizacion}/{datos.IdCorte}")
    objetivo = Objetivo(TIPO, str(id_plan), None)
    with auditar(
        "CON_CORTE_PREPARADO",
        TIPO,
        usuario,
        ip_cliente(request.scope),
        "",
        str(id_plan),
        solo_fallos=True,
    ):
        cola.puede_solicitar(actor, OPERACION_CORTE, objetivo)
        plan = operar(
            "PREPARAR",
            usuario,
            id_plan,
            actor,
            manifiesto,
            correlacion=obtener_trace_id(request.scope),
            origen=ip_cliente(request.scope),
        )
        resumen = {
            "idPlan": str(id_plan),
            "hashPlan": plan.hash_plan,
            "versionObjetivo": plan.version_objetivo,
            "idCorte": str(datos.IdCorte),
            "fechaCorte": datos.FechaCorte,
            "numeroAsiento": datos.NumeroAsiento,
            "idAgencia": datos.IdAgencia,
        }
        vinculo = Vinculo(actor.organizacion, str(id_plan))
        solicitud = cola.solicitar(
            actor,
            CODIGO,
            objetivo,
            resumen,
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
            cola_api.contexto(request, usuario),
            correlacion=vinculo,
        )
        return SolicitudCorte(
            id_solicitud=solicitud,
            estado=vinculo.estado,
            requiere_aprobacion=vinculo.estado == EstadoSolicitud.PENDIENTE,
            id_plan=id_plan,
            hash_plan=plan.hash_plan,
            version_objetivo=plan.version_objetivo,
        )


@router.get("/{id_plan}")
def ver(id_plan: UUID, usuario: Aprobador, actor: cola_api.Actual) -> Manifiesto:
    if not OPERACION_CORTE.permite_aprobar(actor):
        raise problema(403, "SIN_PERMISO", "Se requiere un contador autorizado.")
    return operar("VER", usuario, id_plan, actor)
