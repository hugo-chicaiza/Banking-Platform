from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import Json
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.documentos import (
    EntidadNoResuelta,
    ErrorDocumento,
    problema_documento,
)
from app.core.pdf.respuesta import respuesta_pdf
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    agencia_de_consulta,
    auditar,
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones import identidad, reemplazo
from app.modules.auth import politica_roles
from app.modules.creditos import (
    expediente,
    niveles,
    plan_versionado,
    resolucion,
    situacion,
)
from app.modules.creditos import registro_solicitud as registro
from app.modules.creditos.schemas import CondicionesSeguro, Simulacion

ROLES = ("ASESOR", "ADMIN")
ROLES_LECTURA = (*ROLES, "APROBADOR_CREDITO")
LECTURA = [Depends(require_roles(*ROLES_LECTURA))]
ESCRITURA = [Depends(require_roles(*ROLES))]
router = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)
Db = Annotated[Connection, Depends(cooperativa)]
IdSolicitud = Annotated[int, Path(gt=0, le=9223372036854775807)]


class Solicitud(CamelModel):
    id_solicitud: int
    numero_solicitud: str
    id_cliente: int
    id_sub_producto: int | None
    monto: Decimal
    plazo_meses: int
    cuota_referencial: Decimal
    estado: str
    fecha_solicitud: date


class CambioEstado(CamelModel):
    fecha_hora: datetime
    observacion: str | None
    estado_anterior: str | None
    estado_nuevo: str | None
    codigo_motivo: str | None
    valores: Json[dict[str, object]] | None


class Desistimiento(CamelModel):
    motivo: registro.Motivo


_SOLICITUDES = text("""
    SELECT IdSolicitud AS id_solicitud, NumeroSolicitud AS numero_solicitud,
        s.IdCliente AS id_cliente, IdSubProducto AS id_sub_producto,
        Monto AS monto, PlazoMeses AS plazo_meses, CuotaReferencial AS cuota_referencial,
        Estado AS estado, FechaSolicitud AS fecha_solicitud
    FROM Credito.CreditoSolicitud AS s
    WHERE (CAST(:agencia AS char(3)) IS NULL OR IdAgencia=:agencia)
      AND (
        (CAST(:propias AS int)=1 AND (CAST(:actor AS int) IS NULL OR CreadoPor=:actor)
          AND (Estado<>'REVISION_MANUAL' OR CreadoPor=CAST(:visor AS int)))
        OR (CAST(:revisor AS int)=1 AND Estado='REVISION_MANUAL' AND CreadoPor<>CAST(:visor AS int)
                AND EXISTS (
          SELECT 1 FROM Clientes.Cliente deudor WHERE deudor.IdCliente=s.IdCliente
            AND NULLIF(LTRIM(RTRIM(deudor.Identificacion)), '') IS NOT NULL
            AND LTRIM(RTRIM(deudor.Identificacion))<>:documento
      )
      AND NOT EXISTS (
          SELECT 1
          FROM Credito.Garante g WITH (HOLDLOCK)
          LEFT JOIN Clientes.Cliente titular ON titular.IdCliente=g.IdCliente
          WHERE (g.IdGarante=s.IdGarante OR EXISTS (
              SELECT 1 FROM Credito.CreditoGarante v WITH (HOLDLOCK)
              WHERE v.IdSolicitud=s.IdSolicitud AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
          )) AND (:documento IN (LTRIM(RTRIM(g.Identificacion)), LTRIM(RTRIM(titular.Identificacion))))
      )
          AND EXISTS (
            SELECT 1
            FROM Credito.fn_ConfiguracionVigente('niveles', s.IdTipoCredito, :dia) c
            CROSS APPLY (
              SELECT COALESCE(
                MAX(x.Banda), CASE WHEN MIN(x.Supera)=1 THEN MAX(x.Nivel) END) AS Nivel
              FROM (
                SELECT n.Nivel,
                  CASE WHEN s.Monto>=n.Desde AND (n.Hasta IS NULL OR s.Monto<=n.Hasta)
                       THEN n.Nivel END AS Banda,
                  CASE WHEN s.Monto>n.Hasta THEN 1 ELSE 0 END AS Supera
                FROM OPENJSON(c.Filas) WITH (
                  Desde decimal(18,2) '$.montoDesde', Hasta decimal(18,2) '$.montoHasta',
                  Nivel int '$.nivelJerarquiaMinimo'
                ) n
              ) x
            ) r
            WHERE r.Nivel<=CAST(:nivel AS int)
          ))
      )
      AND (CAST(:id AS bigint) IS NULL OR IdSolicitud=:id)
      AND (CAST(:cliente AS int) IS NULL OR s.IdCliente=:cliente)
    ORDER BY IdSolicitud DESC
    OFFSET :desplazamiento ROWS FETCH NEXT :limite ROWS ONLY
""")
_HISTORIAL = text("""
    SELECT FechaHora AS fecha_hora, Observacion AS observacion, EstadoAnterior AS estado_anterior,
        EstadoNuevo AS estado_nuevo, CodigoMotivo AS codigo_motivo, Valores AS valores
    FROM Credito.CreditoSolicitudHistorialEstado
    WHERE IdSolicitud=:id
    ORDER BY FechaHora DESC, IdSolicitudHis DESC
    OFFSET :desplazamiento ROWS FETCH NEXT :limite ROWS ONLY
""")


def _buscar(
    conn: Connection,
    usuario: UsuarioActual,
    id_solicitud: int | None,
    pagina: int,
    limite: int,
    cliente: int | None = None,
) -> list[Solicitud]:
    agencia = agencia_de_consulta(usuario, None)
    visor = exigir_id_interno(usuario.interno())
    actor = visor if "ASESOR" in usuario.roles else None
    revisor = "APROBADOR_CREDITO" in usuario.roles and actor is None
    # PAR-I06: el reemplazo ve además lo que puede decidir, sin perder lo propio
    encargos = (
        []
        if revisor
        else reemplazo.jefes_de_credito(usuario, reemplazo.VER_SOLICITUDES)
    )
    delegado = bool(encargos)
    propias = not revisor and bool(set(ROLES_LECTURA) & set(usuario.roles))
    revisor = revisor or delegado
    dia = registro.hoy()
    nivel = (
        niveles.nivel_visible(
            conn,
            visor,
            [d.delegante.id_interno for d in encargos],
            politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0),
            dia,
        )
        if revisor
        else 0
    )
    documento = expediente.documento_operador(visor) if revisor else None
    if revisor and not propias:
        agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    filas = conn.execute(
        _SOLICITUDES,
        {
            "id": id_solicitud,
            "cliente": cliente,
            "agencia": agencia,
            "actor": actor,
            "visor": visor,
            "documento": documento,
            "revisor": int(revisor),
            "propias": int(propias),
            "nivel": nivel,
            "dia": dia,
            "desplazamiento": (pagina - 1) * limite,
            "limite": limite,
        },
    ).mappings()
    return [Solicitud.model_validate(dict(fila)) for fila in filas]


Pagina = Annotated[int, Query(ge=1, le=100000)]
Limite = Annotated[int, Query(ge=1, le=100)]


@router.get(
    "",
    operation_id="CRE07",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def listar(
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    pagina: Pagina = 1,
    limite: Limite = 25,
    id_cliente: Annotated[
        int | None, Query(alias="idCliente", gt=0, le=2147483647)
    ] = None,
) -> list[Solicitud]:
    response.headers["Cache-Control"] = "no-store"
    return _buscar(conn, usuario, None, pagina, limite, id_cliente)


@router.get(
    "/{idSolicitud}",
    operation_id="CRE08",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def detalle(
    idSolicitud: IdSolicitud, conn: Db, usuario: UsuarioActual, response: Response
) -> Solicitud:
    filas = _buscar(conn, usuario, idSolicitud, 1, 1)
    if not filas:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    response.headers["Cache-Control"] = "no-store"
    return filas[0]


@router.get(
    "/{idSolicitud}/historial",
    operation_id="CRE11",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def historial(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    pagina: Pagina = 1,
    limite: Limite = 25,
) -> list[CambioEstado]:
    detalle(idSolicitud, conn, usuario, response)
    filas = conn.execute(
        _HISTORIAL,
        {"id": idSolicitud, "desplazamiento": (pagina - 1) * limite, "limite": limite},
    ).mappings()
    return [CambioEstado.model_validate(dict(fila)) for fila in filas]


@router.get(
    "/{idSolicitud}/expediente-aprobacion",
    operation_id="CREExpedienteAprobacion",
    openapi_extra={"x-roles": ["APROBADOR_CREDITO"]},
    dependencies=[Depends(require_roles("APROBADOR_CREDITO"))],
)
def expediente_aprobacion(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> expediente.Expediente:
    actor = exigir_id_interno(usuario.interno())
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    # Antes de la transacción: puede consultar al proveedor de identidad
    delegaciones = reemplazo.acceso_de_credito(usuario, "creditos.solicitud.resolver")
    with (
        auditar(
            "CRE_EXPEDIENTE_CONSULTADO",
            "Credito.CreditoSolicitud",
            usuario,
            ip_cliente(request.scope),
            "consulta de expediente de aprobacion",
            str(idSolicitud),
        ) as evento,
        conn.begin(),
    ):
        resultado = expediente.consultar(
            conn,
            idSolicitud,
            agencia,
            actor,
            niveles.nivel_visible(
                conn,
                actor,
                [d.delegante.id_interno for d in delegaciones or []],
                nivel,
                registro.hoy(),
            ),
            ver_financiero=situacion.VER_FINANCIERO in usuario.permisos,
        )
        evento.confirmar(conn)
    # Fuera de la transacción anterior: el bloqueo de lectura ya se soltó y pedir el de
    # actualización no se cruza con una decisión en curso
    resultado.puede_decidir = resolucion.puede_decidir(
        conn, idSolicitud, agencia, usuario, delegaciones, nivel, registro.hoy()
    )
    response.headers["Cache-Control"] = "no-store"
    return resultado


_TABLA = "Credito.CreditoSolicitud"
_DESISTIR = text("""
    UPDATE Credito.CreditoSolicitud
    SET Estado='DESISTIDA', FechaResolucion=CAST(SYSDATETIMEOFFSET()
        AT TIME ZONE 'SA Pacific Standard Time' AS datetime2)
    OUTPUT DELETED.Estado
    WHERE IdSolicitud=:id AND Estado IN ('REGISTRADA','REVISION_MANUAL','APROBADA')
      AND CreadoPor=:actor
""")


@router.post(
    "/{idSolicitud}/resolucion",
    operation_id="CRE09",
    dependencies=[
        Depends(require_roles("APROBADOR_CREDITO")),
        Depends(require_permiso(resolucion.PERMISO)),
    ],
    openapi_extra={"x-roles": ["APROBADOR_CREDITO"]},
)
def decidir_solicitud(
    idSolicitud: IdSolicitud,
    datos: resolucion.Decision,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> resolucion.Resultado:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organizacion activa."
        )
    vigente = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    vigente.alcance(agencia)
    if not reemplazo.usadas(usuario) and (
        "APROBADOR_CREDITO" not in vigente.roles
        or resolucion.PERMISO not in vigente.permisos
    ):
        raise problema(
            403, "SIN_PERMISO", "La identidad ya no puede decidir sobre creditos."
        )
    actor = vigente.id_interno
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    with (
        auditar(
            "CRE_DECISION",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "decision de credito",
            str(idSolicitud),
        ) as evento,
        conn.begin(),
    ):
        resultado = resolucion.decidir(
            conn,
            idSolicitud,
            agencia,
            actor,
            nivel,
            datos,
            registro.hoy(),
            usuario=usuario,
        )
        voto = conn.execute(
            text("""
                SELECT IdAprobacion,NivelJerarquia,Organo,Ponderacion
                FROM Credito.CreditoAprobacion
                WHERE IdSolicitud=:solicitud AND UsuarioID=:actor
            """),
            {"solicitud": idSolicitud, "actor": actor},
        ).one()
        evento.confirmar(
            conn,
            cambios={
                "idAprobacion": str(voto.IdAprobacion),
                "estado": resultado.estado,
                "idHistorial": str(resultado.id_historial)
                if resultado.id_historial
                else None,
                "decision": datos.decision,
                "nivel": voto.NivelJerarquia,
                "organo": voto.Organo,
                "ponderacion": voto.Ponderacion,
                "motivos": resultado.motivos,
                "monto": str(resultado.monto) if resultado.monto is not None else None,
                "plazo": resultado.plazo_meses,
            },
        )
        if resultado.estado == "APROBADA":
            _auditar_plan(conn, usuario, request, idSolicitud)
    response.headers["Cache-Control"] = "no-store"
    return resultado


def _auditar_plan(
    conn: Connection, usuario: UsuarioActual, request: Request, id_: int
) -> None:
    encolar_evento(
        conn,
        codigo="CRE_PLAN_GUARDADO",
        sujeto=usuario.id_usuario,
        organizacion=usuario.id_organizacion,
        roles=list(usuario.roles),
        agencia=usuario.agencia(),
        sesion=usuario.id_sesion,
        origen=ip_cliente(request.scope),
        canal="API",
        tabla=_TABLA,
        id_objetivo=str(id_),
        descripcion="plan asociado a la aprobacion",
        cambios={"pdfAlmacenado": not get_settings().creditos_omitir_mongo_plan_pdf},
    )


@router.post(
    "/{idSolicitud}/confirmacion-condiciones",
    dependencies=[Depends(require_roles("ASESOR"))],
    openapi_extra={"x-roles": ["ASESOR"]},
)
def confirmar_condiciones(
    idSolicitud: IdSolicitud,
    datos: resolucion.Confirmacion,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> resolucion.Resultado:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    with (
        auditar(
            "CRE_DECISION",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "confirmacion de condiciones",
            str(idSolicitud),
        ) as evento,
        conn.begin(),
    ):
        resultado = resolucion.confirmar(
            conn, idSolicitud, agencia, actor, datos, registro.hoy()
        )
        evento.confirmar(
            conn,
            cambios={
                "estado": resultado.estado,
                "idHistorial": str(resultado.id_historial)
                if resultado.id_historial
                else None,
                "acto": "confirmacion",
                "referenciaAceptacion": str(datos.referencia_aceptacion),
                "monto": str(resultado.monto) if resultado.monto is not None else None,
                "plazo": resultado.plazo_meses,
            },
        )
        _auditar_plan(conn, usuario, request, idSolicitud)
    response.headers["Cache-Control"] = "no-store"
    return resultado


class VotoCredito(CamelModel):
    decision: str
    fecha_utc: datetime
    observacion: str


class SeguimientoDecision(CamelModel):
    estado: str
    votos: list[VotoCredito]
    monto_propuesto: Decimal | None
    plazo_propuesto: int | None
    confirmacion_pendiente: bool
    condiciones_seguro: CondicionesSeguro | None = None
    inicio_vigencia: date | None


@router.get(
    "/{idSolicitud}/resolucion",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def consultar_resolucion(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> SeguimientoDecision:
    try:
        detalle(idSolicitud, conn, usuario, response)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        _autorizar_plan(idSolicitud, conn, usuario)
    datos = (
        conn.execute(
            text("""
        SELECT s.Estado AS estado,s.IdAgencia AS agencia,s.InicioVigenciaAprobacion AS inicio_vigencia,
               c.Monto AS monto_propuesto,c.Plazo AS plazo_propuesto,c.Simulacion AS plan_propuesto,
               CAST(CASE WHEN s.Estado='REVISION_MANUAL' AND c.RequiereConfirmacion=1
                   AND c.ConfirmadoUTC IS NULL AND c.VotosRequeridos<=(
                       SELECT COUNT(*) FROM Credito.CreditoAprobacion a
                       WHERE a.IdSolicitud=s.IdSolicitud AND a.Decision='APROBAR'
                   ) THEN 1 ELSE 0 END AS bit) AS confirmacion_pendiente
        FROM Credito.CreditoSolicitud s
        LEFT JOIN Credito.CreditoCondicionesAprobacion c ON c.IdSolicitud=s.IdSolicitud
        WHERE s.IdSolicitud=:id
    """),
            {"id": idSolicitud},
        )
        .mappings()
        .one()
    )
    votos = (
        conn.execute(
            text("""
        SELECT Decision AS decision,FechaUTC AS fecha_utc,Observacion AS observacion
        FROM Credito.CreditoAprobacion WHERE IdSolicitud=:id ORDER BY IdAprobacion
    """),
            {"id": idSolicitud},
        )
        .mappings()
        .all()
    )
    response.headers["Cache-Control"] = "no-store"
    # Si la exigencia subió después de votar, todavía faltan firmas
    pendiente = bool(datos["confirmacion_pendiente"]) and resolucion.votacion_completa(
        conn, idSolicitud, datos["agencia"], registro.hoy()
    )
    plan = datos["plan_propuesto"]
    seguro = (
        Simulacion.model_validate_json(plan).condiciones_seguro
        if plan and pendiente
        else None
    )
    return SeguimientoDecision.model_validate(
        {
            **datos,
            "votos": votos,
            "confirmacion_pendiente": pendiente,
            "condiciones_seguro": seguro,
        }
    )


ModoDescargaPlan = Literal["ARCHIVADO", "GENERADO", "NO_DISPONIBLE"]


class VersionPlan(CamelModel):
    version_plan: int
    fecha_plan: date
    tamano: int
    modo_descarga: ModoDescargaPlan


def _modo_descarga_plan(
    estado: str, almacenado: bool, tiene_plan: bool, omitir_mongo: bool
) -> ModoDescargaPlan:
    if almacenado and not omitir_mongo:
        return "ARCHIVADO"
    if estado == "APROBADA" and tiene_plan:
        return "GENERADO"
    return "NO_DISPONIBLE"


_ACCESO_PLAN = text("""
    SELECT s.Estado FROM Credito.CreditoSolicitud s WITH (HOLDLOCK)
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia AND (
        s.CreadoPor=:actor OR (:revisor=1 AND EXISTS (
            SELECT 1 FROM Credito.CreditoAprobacion a
            WHERE a.IdSolicitud=s.IdSolicitud AND a.UsuarioID=:actor
        ))
    )
""")


def _autorizar_plan(id_: int, conn: Connection, usuario: UsuarioActual) -> str:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    estado = conn.execute(
        _ACCESO_PLAN,
        {
            "id": id_,
            "agencia": agencia,
            "actor": actor,
            "revisor": int(
                resolucion.PERMISO in usuario.permisos
                and "APROBADOR_CREDITO" in usuario.roles
            ),
        },
    ).scalar()
    if estado is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    return estado


@router.get(
    "/{idSolicitud}/planes",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def listar_planes(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> list[VersionPlan]:
    estado = _autorizar_plan(idSolicitud, conn, usuario)
    omitir_mongo = get_settings().creditos_omitir_mongo_plan_pdf
    filas = conn.execute(
        text("""
        SELECT VersionPlan AS version_plan, FechaPlan AS fecha_plan, Tamano AS tamano,
            PdfAlmacenado AS almacenado,
            CAST(CASE WHEN PlanEstructurado IS NULL THEN 0 ELSE 1 END AS bit) AS tiene_plan
        FROM Credito.CreditoPlanDocumento WHERE IdSolicitud=:id ORDER BY VersionPlan DESC
    """),
        {"id": idSolicitud},
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [
        VersionPlan(
            version_plan=fila["version_plan"],
            fecha_plan=fila["fecha_plan"],
            tamano=fila["tamano"],
            modo_descarga=_modo_descarga_plan(
                estado, fila["almacenado"], fila["tiene_plan"], omitir_mongo
            ),
        )
        for fila in filas
    ]


@router.get(
    "/{idSolicitud}/planes/{version}",
    dependencies=LECTURA,
    openapi_extra={"x-roles": ROLES_LECTURA},
)
def descargar_plan(
    idSolicitud: IdSolicitud,
    version: Annotated[int, Path(gt=0, le=32767)],
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    with (
        auditar(
            "CRE_PLAN_DESCARGADO",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "descarga de plan",
            str(idSolicitud),
        ) as evento,
        conn.begin(),
    ):
        estado = _autorizar_plan(idSolicitud, conn, usuario)
        omitir_mongo = get_settings().creditos_omitir_mongo_plan_pdf
        fila = (
            conn.execute(
                text("""
            SELECT ClaveDocumento, HashSha256, PdfAlmacenado, FechaPlan,
                CASE WHEN PdfAlmacenado=0 OR :omitir_mongo=1 THEN PlanEstructurado END AS PlanEstructurado
            FROM Credito.CreditoPlanDocumento
            WHERE IdSolicitud=:id AND VersionPlan=:version
        """),
                {"id": idSolicitud, "version": version, "omitir_mongo": omitir_mongo},
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(404, "PLAN_NO_ENCONTRADO", "El plan no existe.")
        modo = _modo_descarga_plan(
            estado,
            fila["PdfAlmacenado"],
            bool(fila["PlanEstructurado"]),
            omitir_mongo,
        )
        if modo == "NO_DISPONIBLE":
            raise problema(
                503, "PLAN_NO_DISPONIBLE", "El PDF de esta versión no está disponible."
            )
        try:
            if modo == "GENERADO":
                plan = Simulacion.model_validate_json(fila["PlanEstructurado"])
                contenido = plan_versionado.generar_pdf(
                    conn, idSolicitud, version, fila["FechaPlan"], plan
                )
            else:
                contenido = plan_versionado.leer_pdf(
                    fila["ClaveDocumento"],
                    bytes(fila["HashSha256"]),
                    fila["PdfAlmacenado"],
                ).contenido
        except EntidadNoResuelta as exc:
            raise problema_documento(exc) from None
        except (ErrorDocumento, ValueError) as exc:
            raise problema(
                503, "PLAN_NO_DISPONIBLE", "No se pudo preparar el PDF del plan."
            ) from exc
        evento.confirmar(
            conn,
            cambios={"version": version, "generadoAlDescargar": modo == "GENERADO"},
        )
    return respuesta_pdf(contenido, f"plan-{idSolicitud}-v{version}.pdf")


@router.post(
    "",
    operation_id="CRE06",
    status_code=201,
    dependencies=ESCRITURA,
    openapi_extra={"x-roles": ROLES},
)
def registrar(
    datos: registro.NuevaSolicitud,
    request: Request,
    response: Response,
    conn: Db,
    usuario: UsuarioActual,
) -> Solicitud:
    actor = exigir_id_interno(usuario.interno())
    agencia = agencia_de_consulta(usuario, None)
    ip = ip_cliente(request.scope)
    conn = conn.execution_options(isolation_level="SERIALIZABLE")
    with (
        auditar(
            "CRE_SOLICITUD_REGISTRADA", _TABLA, usuario, ip, "registro de solicitud"
        ) as evento,
        conn.begin(),
    ):
        id_solicitud = registro.registrar(conn, datos, agencia, actor)
        respuesta = detalle(id_solicitud, conn, usuario, response)
        evento.confirmar(conn, id_objetivo=str(id_solicitud))
        id_historial = conn.execute(
            text("""
                SELECT IdSolicitudHis FROM Credito.CreditoSolicitudHistorialEstado
                WHERE IdSolicitud=:id AND EstadoAnterior='REGISTRADA' AND EstadoNuevo=:estado
            """),
            {"id": id_solicitud, "estado": respuesta.estado},
        ).scalar_one()
        encolar_evento(
            conn,
            codigo="CRE_SOLICITUD_EVALUADA",
            sujeto=usuario.id_usuario,
            organizacion=usuario.id_organizacion,
            roles=list(usuario.roles),
            agencia=agencia,
            sesion=usuario.id_sesion,
            origen=ip,
            canal="API",
            tabla=_TABLA,
            id_objetivo=str(id_solicitud),
            descripcion="evaluación de solicitud",
            cambios={
                "estado": respuesta.estado,
                "idHistorial": str(id_historial),
                "nivelJerarquia": politica_roles.nivel_auditado(usuario.roles),
                "principal": str(respuesta.monto),
                "plazo": respuesta.plazo_meses,
            },
        )
        if respuesta.estado == "APROBADA":
            _auditar_plan(conn, usuario, request, id_solicitud)
        if datos.id_garante is not None and respuesta.estado != "RECHAZADA":
            encolar_evento(
                conn,
                codigo="CRE_GARANTE_VINCULADO",
                sujeto=usuario.id_usuario,
                organizacion=usuario.id_organizacion,
                roles=list(usuario.roles),
                agencia=agencia,
                sesion=usuario.id_sesion,
                origen=ip,
                canal="API",
                tabla=_TABLA,
                id_objetivo=str(id_solicitud),
                descripcion="vinculación de garante",
                cambios={"idGarante": datos.id_garante},
            )
    return respuesta


@router.post(
    "/{idSolicitud}/desistimiento",
    operation_id="CRE10",
    dependencies=ESCRITURA,
    openapi_extra={"x-roles": ROLES},
)
def desistir(
    idSolicitud: IdSolicitud,
    datos: Desistimiento,
    request: Request,
    response: Response,
    conn: Db,
    usuario: UsuarioActual,
) -> Solicitud:
    actor = exigir_id_interno(usuario.interno())
    with (
        auditar(
            "CRE_SOLICITUD_DESISTIDA",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "desistimiento",
            str(idSolicitud),
        ) as evento,
        conn.begin(),
    ):
        detalle(idSolicitud, conn, usuario, response)
        anterior = conn.execute(
            _DESISTIR, {"id": idSolicitud, "actor": actor}
        ).scalar_one_or_none()
        if anterior is None:
            raise problema(
                409,
                "DESISTIMIENTO_NO_PERMITIDO",
                "La solicitud no admite desistimiento por este usuario.",
            )
        conn.execute(
            registro._HISTORIAL,
            {
                "id": idSolicitud,
                "actor": actor,
                "anterior": anterior,
                "estado": "DESISTIDA",
                "codigo": "DESISTIMIENTO",
                "motivo": datos.motivo,
                "valores": None,
            },
        )
        evento.confirmar(conn)
        return detalle(idSolicitud, conn, usuario, response)


@router.post(
    "/{idSolicitud}/desembolso",
    operation_id="CREDesembolso",
    dependencies=[
        Depends(require_roles("SUPERVISOR", "ADMIN")),
        Depends(require_permiso("cre-desembolsar")),
    ],
    openapi_extra={"x-roles": ["SUPERVISOR", "ADMIN"]},
)
def desembolsar(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> dict[str, object]:
    from app.modules.contabilidad.service import obtener_fecha_contable_actual
    from app.modules.creditos import desembolso, desembolso_sis
    from app.modules.creditos.desembolso_consulta import operador_desembolso

    agencia, actor = operador_desembolso(usuario)
    response.headers["Cache-Control"] = "no-store"
    with conn.begin():
        previo = desembolso_sis.comprobante(conn, idSolicitud, agencia, actor)
        if previo is not None:
            return previo
        desembolso.validar_desembolso(
            conn,
            idSolicitud,
            agencia,
            actor,
            obtener_fecha_contable_actual(conn)["fecha"],
        )
        orden = desembolso_sis.preparar_orden(conn, idSolicitud, agencia)
        canal = conn.execute(
            text(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'"
            )
        ).scalar_one_or_none()
        if canal is None:
            raise problema(
                409, "CANAL_NO_DISPONIBLE", "El canal SIS no está configurado."
            )

    desembolso_sis.ejecutar(
        conn,
        orden,
        canal,
        "ECU",
        usuario,
        actor,
        ip_cliente(request.scope),
    )
    with conn.begin():
        confirmado = desembolso_sis.comprobante(conn, idSolicitud, agencia, actor)
        if confirmado is None:
            raise problema(
                503, "COMPROBANTE_NO_DISPONIBLE", "No se pudo recuperar el comprobante."
            )
        return confirmado


@router.post(
    "/{idSolicitud}/desembolso/reverso",
    operation_id="CREReversoDesembolso",
    status_code=202,
    dependencies=[
        Depends(require_roles("SUPERVISOR", "ADMIN")),
        Depends(require_permiso("cre-desembolsar")),
    ],
    openapi_extra={"x-roles": ["SUPERVISOR", "ADMIN"]},
)
def solicitar_reverso_desembolso(
    idSolicitud: IdSolicitud, usuario: UsuarioActual, request: Request
) -> dict[str, int]:
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.creditos.desembolso_reverso import CODIGO
    from app.modules.parametros.service import hoy

    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = aprobaciones.actual(usuario)
    actor.alcance(agencia)
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        CODIGO,
        Objetivo("DesembolsoCredito", str(idSolicitud), agencia),
        {},
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return {"idSolicitudAprobacion": id_solicitud}
