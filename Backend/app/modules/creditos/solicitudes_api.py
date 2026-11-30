from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import agencia_de_consulta, exigir_id_interno

ROLES = ("ASESOR", "ADMIN")
router = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(require_roles(*ROLES))],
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


_SOLICITUDES = text("""
    SELECT IdSolicitud AS id_solicitud, NumeroSolicitud AS numero_solicitud,
        IdCliente AS id_cliente, IdSubProducto AS id_sub_producto,
        Monto AS monto, PlazoMeses AS plazo_meses, CuotaReferencial AS cuota_referencial,
        Estado AS estado, FechaSolicitud AS fecha_solicitud
    FROM Credito.CreditoSolicitud
    WHERE (CAST(:agencia AS char(3)) IS NULL OR IdAgencia=:agencia)
      AND (CAST(:actor AS int) IS NULL OR CreadoPor=:actor)
      AND (Estado<>'REVISION_MANUAL' OR CreadoPor=CAST(:visor AS int))
      AND (CAST(:id AS bigint) IS NULL OR IdSolicitud=:id)
    ORDER BY IdSolicitud DESC
    OFFSET :desplazamiento ROWS FETCH NEXT :limite ROWS ONLY
""")
_HISTORIAL = text("""
    SELECT FechaHora AS fecha_hora, Observacion AS observacion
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
) -> list[Solicitud]:
    agencia = agencia_de_consulta(usuario, None)
    visor = exigir_id_interno(usuario.interno())
    actor = visor if "ASESOR" in usuario.roles else None
    filas = conn.execute(
        _SOLICITUDES,
        {
            "id": id_solicitud,
            "agencia": agencia,
            "actor": actor,
            "visor": visor,
            "desplazamiento": (pagina - 1) * limite,
            "limite": limite,
        },
    ).mappings()
    return [Solicitud.model_validate(dict(fila)) for fila in filas]


Pagina = Annotated[int, Query(ge=1, le=100000)]
Limite = Annotated[int, Query(ge=1, le=100)]


@router.get("", operation_id="CRE07", openapi_extra={"x-roles": ROLES})
def listar(
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    pagina: Pagina = 1,
    limite: Limite = 25,
) -> list[Solicitud]:
    response.headers["Cache-Control"] = "no-store"
    return _buscar(conn, usuario, None, pagina, limite)


@router.get("/{idSolicitud}", operation_id="CRE08", openapi_extra={"x-roles": ROLES})
def detalle(
    idSolicitud: IdSolicitud, conn: Db, usuario: UsuarioActual, response: Response
) -> Solicitud:
    filas = _buscar(conn, usuario, idSolicitud, 1, 1)
    if not filas:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    response.headers["Cache-Control"] = "no-store"
    return filas[0]


@router.get(
    "/{idSolicitud}/historial", operation_id="CRE11", openapi_extra={"x-roles": ROLES}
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
