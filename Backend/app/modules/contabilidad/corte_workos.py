"""Autoriza el corte E2-01 con las identidades de la sesión WorkOS."""

import json
from contextlib import nullcontext
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
)
from sqlalchemy import URL, Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente, obtener_trace_id
from app.core.api.schemas import CamelModel, DecimalJSON, ValidarDecimal
from app.core.config.settings import get_settings
from app.core.database.entidad import instalar_contexto
from app.core.database.procedimientos import ejecutar_con_salidas
from app.core.security.auth import Usuario, UsuarioActual, require_permiso
from app.core.security.operador import auditar
from app.modules.aprobaciones import router as cola_api
from app.modules.aprobaciones.contratos import EstadoSolicitud, IdSolicitud
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Operacion
from app.modules.aprobaciones.registro import Plan as Cambio
from app.modules.contabilidad.repository import generar_numero_asiento

router = APIRouter(prefix="/cortes-e201", route_class=ProblemDetailsRoute)
PERMISO_PREPARAR = "con-reclasificacion-preparar"
PERMISO_APROBAR = "con-reclasificacion-aprobar"
Preparador = Annotated[Usuario, Depends(require_permiso(PERMISO_PREPARAR))]


def _autorizar_lectura(permiso: str):
    def autorizar(usuario: UsuarioActual) -> Usuario:
        if "ADMIN" in usuario.roles or (
            "CONTADOR" in usuario.roles and permiso in usuario.permisos
        ):
            return usuario
        raise problema(403, "SIN_PERMISO", "No tiene acceso a la consulta del corte.")

    return autorizar


LectorContexto = Annotated[Usuario, Depends(_autorizar_lectura(PERMISO_PREPARAR))]
LectorManifiesto = Annotated[Usuario, Depends(_autorizar_lectura(PERMISO_APROBAR))]


MontoCorte = Annotated[
    Decimal, Field(ge=0, max_digits=18, decimal_places=2), ValidarDecimal
]
_monto_corte = TypeAdapter(MontoCorte)
_lineas_corte = TypeAdapter(Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)])


def _validar_monto_historico(valor: object) -> None:
    importe = _monto_corte.validate_python(valor)
    if isinstance(valor, DecimalJSON) and importe != Decimal(str(float(valor))):
        raise ValueError(
            "En el formato histórico, indique el monto exacto como cadena decimal."
        )


class Plan(BaseModel):
    """Formato histórico admitido durante la transición de los clientes."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"deprecated": True})

    IdCorte: UUID
    FechaCorte: str = Field(min_length=10, max_length=35)
    NumeroAsiento: str = Field(min_length=1, max_length=20)
    IdFechaContable: int = Field(strict=True, gt=0, le=2_147_483_647)
    IdAgencia: str = Field(min_length=3, max_length=3)
    Controles: list[dict[str, Any]] = Field(min_length=1, max_length=1000)
    ConciliacionAhorro: dict[str, Any]

    @field_validator("Controles")
    @classmethod
    def _montos_fisicos(cls, filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for fila in filas:
            _validar_monto_historico(fila.get("Monto"))
        return filas

    @field_validator("ConciliacionAhorro")
    @classmethod
    def _montos_conciliacion(cls, fila: dict[str, Any]) -> dict[str, Any]:
        for campo in (
            "Libro210135",
            "LibroPN",
            "LibroPJ",
            "OperativoPN",
            "OperativoPJ",
        ):
            _validar_monto_historico(fila.get(campo))
        _lineas_corte.validate_python(fila.get("LineasSinMapeo"))
        return fila


AuxiliarEfectivo = Literal["11010505", "11010510", "11010515"]
Evidencia = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class ControlFisico(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo_auxiliar: AuxiliarEfectivo
    id_custodio: str = Field(min_length=1, max_length=60)
    monto: MontoCorte
    fuente: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
    ]
    evidencia: Evidencia


class PreparacionCorte(CamelModel):
    model_config = ConfigDict(extra="forbid")
    controles_fisicos: list[ControlFisico] = Field(max_length=998)
    evidencia_conciliacion: Evidencia


class Custodio(CamelModel):
    codigo_auxiliar: AuxiliarEfectivo
    id_custodio: str
    nombre: str
    id_agencia: str | None = None
    saldo_operativo: Decimal


class SaldoAuxiliar(CamelModel):
    codigo_auxiliar: str
    saldo_contable: Decimal
    saldo_operativo: Decimal
    saldo_origen_mapeado: Decimal | None = None
    diferencia: Decimal | None = None


class ContextoPreparacion(CamelModel):
    id_agencia: str
    id_fecha_contable: int
    fecha_contable: date
    fecha_captura: datetime
    libro110105: Decimal
    libro210135: Decimal
    lineas_sin_mapeo: int
    diferencia_efectivo: Decimal = Decimal(0)
    diferencia_ahorro: Decimal = Decimal(0)
    auxiliares: list[SaldoAuxiliar]
    custodios: list[Custodio]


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
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    instalar_contexto(engine)
    return engine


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
    id_corte: UUID
    numero_asiento: str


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
    PERMISO_APROBAR,
    Corte(),
    permiso_ejecucion=PERMISO_PREPARAR,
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
    conexion: Connection | None = None,
) -> Manifiesto:
    try:
        transaccion = (
            motor_corte().begin() if conexion is None else nullcontext(conexion)
        )
        with transaccion as conn:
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


def _consultar_contexto(
    conn: Connection, usuario: Usuario, actor: Actor, id_plan: UUID | None = None
) -> dict[str, Any]:
    try:
        fila = (
            conn.execute(
                text("EXEC E201.usp_ContextoPreparacion :agencia, :plan, :org"),
                {
                    "agencia": usuario.agencia(),
                    "plan": str(id_plan) if id_plan else None,
                    "org": actor.organizacion,
                },
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(
                409, "PLAN_NO_APROBABLE", "El manifiesto no está disponible."
            )
        return dict(fila)
    except DBAPIError as exc:
        error = str(exc.orig)
        if "(56420)" in error:
            raise problema(
                403, "ACCESO_EXCLUSIVO_MATRIZ", "Se requiere una Matriz activa."
            ) from None
        if "(56425)" in error:
            raise problema(
                409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable."
            ) from None
        if "(2812)" in error:
            raise problema(
                503, "CORTE_NO_CONFIGURADO", "Falta instalar la preparación E2-01."
            ) from None
        raise


def _desglosar(fila: dict[str, Any]) -> ContextoPreparacion:
    contexto = ContextoPreparacion.model_validate_json(fila["Contexto"])
    for auxiliar in contexto.auxiliares:
        if auxiliar.codigo_auxiliar.startswith("21"):
            origen = auxiliar.saldo_origen_mapeado or Decimal(0)
            auxiliar.saldo_origen_mapeado = origen
            auxiliar.diferencia = origen - auxiliar.saldo_operativo
            contexto.diferencia_ahorro -= auxiliar.saldo_operativo
        else:
            contexto.diferencia_efectivo -= auxiliar.saldo_operativo
    contexto.diferencia_ahorro += contexto.libro210135
    contexto.diferencia_efectivo += contexto.libro110105
    return contexto


@router.get("/contexto", operation_id="CONContextoPreparacionE201")
def contexto_preparacion(
    usuario: LectorContexto, actor: cola_api.Actual, cola: cola_api.Cola
) -> ContextoPreparacion:
    """Consulta saldos y custodios desde Matriz para preparar o supervisar el corte."""
    if "ADMIN" not in actor.roles:
        cola.puede_solicitar(actor, OPERACION_CORTE, Objetivo(TIPO, "", None))
    with (
        motor_corte()
        .connect()
        .execution_options(isolation_level="SERIALIZABLE") as conn
    ):
        return _desglosar(_consultar_contexto(conn, usuario, actor))


def _contenido_institucional(
    datos: PreparacionCorte, contexto: ContextoPreparacion
) -> dict[str, Any]:
    esperados = {(c.codigo_auxiliar, c.id_custodio) for c in contexto.custodios}
    controles = {(c.codigo_auxiliar, c.id_custodio): c for c in datos.controles_fisicos}
    if esperados != controles.keys() or len(controles) != len(datos.controles_fisicos):
        raise problema(
            422,
            "CONTROLES_FISICOS_INVALIDOS",
            "Entregue un control físico por cada custodio informado por el sistema.",
        )
    efectivo = sum((c.monto for c in controles.values()), Decimal(0))
    ahorro = [a for a in contexto.auxiliares if a.codigo_auxiliar.startswith("21")]
    if (
        contexto.lineas_sin_mapeo
        or contexto.diferencia_ahorro
        or any(a.diferencia for a in ahorro)
        or efectivo != contexto.libro110105
    ):
        raise problema(
            409,
            "CORTE_NO_CONCILIADO",
            "Revise las diferencias del mayor, los controles físicos y el mapeo de ahorro.",
        )
    fisicos = [
        {
            "CodigoAuxiliar": c.codigo_auxiliar,
            "IdCustodio": c.id_custodio,
            "Monto": str(c.monto),
            "Fuente": c.fuente,
            "Evidencia": c.evidencia,
        }
        for c in controles.values()
    ]
    for auxiliar in ("11010505", "11010510", "11010515"):
        if not any(codigo == auxiliar for codigo, _ in esperados):
            fisicos.append(
                {
                    "CodigoAuxiliar": auxiliar,
                    "IdCustodio": "SIN_CUSTODIOS",
                    "Monto": "0.00",
                    "Fuente": "Sistema: sin custodios",
                    "Evidencia": datos.evidencia_conciliacion,
                }
            )
    for a, titular in zip(ahorro, ("PN", "PJ"), strict=True):
        fisicos.append(
            {
                "CodigoAuxiliar": a.codigo_auxiliar,
                "IdCustodio": titular,
                "Monto": str(a.saldo_operativo),
                "Fuente": "Sistema: saldos operativos",
                "Evidencia": datos.evidencia_conciliacion,
            }
        )
    pn, pj = ahorro
    return {
        "IdCorte": str(uuid4()),
        "FechaCorte": contexto.fecha_contable.isoformat(),
        "IdFechaContable": contexto.id_fecha_contable,
        "IdAgencia": contexto.id_agencia,
        "Alcance": "EFECTIVO_AHORRO",
        "Controles": fisicos,
        "DiferenciasControlFisico": {
            codigo: str(
                sum(
                    (
                        c.monto
                        for c in controles.values()
                        if c.codigo_auxiliar == codigo
                    ),
                    Decimal(0),
                )
                - next(
                    a.saldo_operativo
                    for a in contexto.auxiliares
                    if a.codigo_auxiliar == codigo
                )
            )
            for codigo in ("11010505", "11010510", "11010515")
        },
        "ContextoSistema": contexto.model_dump(mode="json"),
        "ConciliacionAhorro": {
            "Libro210135": str(contexto.libro210135),
            "LibroPN": str(pn.saldo_origen_mapeado),
            "LibroPJ": str(pj.saldo_origen_mapeado),
            "OperativoPN": str(pn.saldo_operativo),
            "OperativoPJ": str(pj.saldo_operativo),
            "LineasSinMapeo": contexto.lineas_sin_mapeo,
            "EsEnsayo": False,
            "Evidencia": datos.evidencia_conciliacion,
        },
    }


def _congelar(
    datos: PreparacionCorte,
    usuario: Usuario,
    actor: Actor,
    id_plan: UUID,
    request: Request,
) -> Manifiesto:
    entrada = datos.model_dump(mode="json")
    entrada["controles_fisicos"].sort(
        key=lambda fila: (fila["codigo_auxiliar"], fila["id_custodio"])
    )
    with (
        motor_corte()
        .connect()
        .execution_options(isolation_level="SERIALIZABLE") as conn,
        conn.begin(),
    ):
        fila = _consultar_contexto(conn, usuario, actor, id_plan)
        if "Contenido" in fila:
            contenido = json.loads(fila["Contenido"])
            if contenido.get("ControlesPresentados") != entrada:
                raise problema(
                    409, "PLAN_NO_APROBABLE", "La clave ya se us? con otros controles."
                )
            return Manifiesto(
                id_plan=id_plan,
                contenido=fila["Contenido"],
                hash_plan=fila["HashPlan"],
                version_objetivo=fila["VersionObjetivo"],
            )
        contexto = _desglosar(fila)
        contenido = _contenido_institucional(datos, contexto)
        contenido["ControlesPresentados"] = entrada
        contenido["NumeroAsiento"] = generar_numero_asiento(
            conn, contexto.fecha_contable, contexto.id_agencia
        )
        return operar(
            "PREPARAR",
            usuario,
            id_plan,
            actor,
            json.dumps(contenido, ensure_ascii=False),
            conexion=conn,
            correlacion=obtener_trace_id(request.scope),
            origen=ip_cliente(request.scope),
        )


@router.post("", status_code=202)
def preparar(
    datos: PreparacionCorte | Plan,
    usuario: Preparador,
    request: Request,
    actor: cola_api.Actual,
    cola: cola_api.Cola,
    idempotency_key: Annotated[
        str | None,
        Header(
            description="Obligatoria al presentar controles físicos para un corte nuevo.",
            min_length=8,
            max_length=64,
            pattern=r"^[A-Za-z0-9_-]+$",
        ),
    ] = None,
) -> SolicitudCorte:
    """Congela el plan institucional y solicita aprobación de otro contador en E0-08."""
    if isinstance(datos, PreparacionCorte):
        claves = request.headers.getlist("idempotency-key")
        if len(claves) != 1 or idempotency_key is None:
            raise problema(
                400, "CABECERA_INVALIDA", "Indique una sola Idempotency-Key válida."
            )
        id_plan = uuid5(
            NAMESPACE_URL,
            f"e201/preparacion/{actor.organizacion}/{actor.sujeto}/{idempotency_key}",
        )
    else:
        if datos.IdAgencia != usuario.agencia():
            raise problema(
                403, "ACCESO_EXCLUSIVO_MATRIZ", "Use la agencia Matriz de la sesión."
            )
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
        if isinstance(datos, PreparacionCorte):
            plan = _congelar(datos, usuario, actor, id_plan, request)
        else:
            contenido = {**datos.model_dump(mode="json"), "Alcance": "EFECTIVO_AHORRO"}
            try:
                manifiesto = json.dumps(
                    contenido, sort_keys=True, ensure_ascii=False, allow_nan=False
                )
            except ValueError:
                raise problema(
                    422, "PLAN_INVALIDO", "El manifiesto contiene un monto no finito."
                ) from None
            plan = operar(
                "PREPARAR",
                usuario,
                id_plan,
                actor,
                manifiesto,
                correlacion=obtener_trace_id(request.scope),
                origen=ip_cliente(request.scope),
            )
        contenido = json.loads(plan.contenido)
        resumen = {
            "idPlan": str(id_plan),
            "hashPlan": plan.hash_plan,
            "versionObjetivo": plan.version_objetivo,
            "idCorte": contenido["IdCorte"],
            "fechaCorte": contenido["FechaCorte"],
            "numeroAsiento": contenido["NumeroAsiento"],
            "idAgencia": contenido["IdAgencia"],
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
            id_corte=contenido["IdCorte"],
            numero_asiento=contenido["NumeroAsiento"],
        )


@router.get("/{id_plan}")
def ver(
    id_plan: UUID, usuario: LectorManifiesto, actor: cola_api.Actual, request: Request
) -> Manifiesto:
    """Consulta el manifiesto congelado para supervisión o revisión en E0-08."""
    if "ADMIN" not in actor.roles and not OPERACION_CORTE.permite_aprobar(actor):
        raise problema(
            403, "SIN_PERMISO", "Se requiere acceso de supervisión o aprobación."
        )
    with auditar(
        "APR_HISTORIAL_CONSULTA",
        TIPO,
        usuario,
        ip_cliente(request.scope),
        "Consulta del manifiesto E2-01.",
        str(id_plan),
    ):
        return operar("VER", usuario, id_plan, actor)
