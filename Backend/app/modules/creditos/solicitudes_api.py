from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import Json
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import (
    agencia_de_consulta,
    auditar,
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.auth import politica_roles
from app.modules.creditos import expediente, situacion
from app.modules.creditos import registro_solicitud as registro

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
      AND (CAST(:actor AS int) IS NULL OR CreadoPor=:actor)
      AND (
        (CAST(:revisor AS int)=0 AND (Estado<>'REVISION_MANUAL' OR CreadoPor=CAST(:visor AS int)))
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
            SELECT 1 FROM Credito.fn_ConfiguracionVigente('niveles', 0, :dia) c
            CROSS APPLY OPENJSON(c.Filas) WITH (
              Desde decimal(18,2) '$.montoDesde', Hasta decimal(18,2) '$.montoHasta',
              Nivel int '$.nivelJerarquiaMinimo'
            ) r
            WHERE s.Monto>=r.Desde AND (r.Hasta IS NULL OR Monto<=r.Hasta)
              AND r.Nivel<=CAST(:nivel AS int)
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
    nivel = (
        politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0) if revisor else 0
    )
    documento = expediente.documento_operador(visor) if revisor else None
    if revisor:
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
            "nivel": nivel,
            "dia": registro.hoy(),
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
            nivel,
            ver_financiero=situacion.VER_FINANCIERO in usuario.permisos,
        )
        evento.confirmar(conn)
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
            cambios={"estado": respuesta.estado},
        )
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
