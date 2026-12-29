from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import agencia_de_consulta, auditar, exigir_id_interno
from app.modules.creditos import garantes, garantias_campos, solicitudes_api
from app.modules.creditos.garantes_schemas import (
    GaranteBienCreate,
    GaranteCreate,
    VincularGaranteRequest,
)

ROLES = garantias_campos.ROLES
router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES))],
)
Db = solicitudes_api.Db
IdGarante = Annotated[int, Path(gt=0, le=2147483647)]
router.include_router(garantias_campos.router)


class Garante(CamelModel):
    id_garante: int
    nombres: str
    apellidos: str | None
    es_externo: bool


class BienRegistrado(CamelModel):
    id_garante_bien: int


_LISTADO = text("""
    SELECT TOP (100) g.IdGarante AS id_garante,g.Nombres AS nombres,
        g.Apellidos AS apellidos,g.EsExterno AS es_externo
    FROM Credito.Garante g LEFT JOIN Clientes.Cliente c ON c.IdCliente=g.IdCliente
    WHERE CAST(:agencia AS char(3)) IS NULL OR COALESCE(g.IdAgenciaRegistro,c.IdAgenciaRegistro)=:agencia
    ORDER BY g.IdGarante DESC
""")


@router.get("/garantes", operation_id="CRE21", openapi_extra={"x-roles": ROLES})
def listar(conn: Db, usuario: UsuarioActual, response: Response) -> list[Garante]:
    response.headers["Cache-Control"] = "no-store"
    return [
        Garante.model_validate(dict(fila))
        for fila in conn.execute(
            _LISTADO, {"agencia": agencia_de_consulta(usuario, None)}
        ).mappings()
    ]


@router.post(
    "/garantes", operation_id="CRE20", status_code=201, openapi_extra={"x-roles": ROLES}
)
def registrar(
    datos: GaranteCreate,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> Garante:
    agencia = agencia_de_consulta(usuario, None)
    with (
        auditar(
            "CRE_GARANTE_REGISTRADO",
            "Credito.Garante",
            usuario,
            ip_cliente(request.scope),
            "registro de garante",
        ) as evento,
        conn.begin(),
    ):
        id_garante = garantes.registrar(conn, datos, agencia or usuario.agencia())
        fila = (
            conn.execute(
                text("""
            SELECT IdGarante AS id_garante,Nombres AS nombres,Apellidos AS apellidos,EsExterno AS es_externo
            FROM Credito.Garante WHERE IdGarante=:id
        """),
                {"id": id_garante},
            )
            .mappings()
            .one()
        )
        evento.confirmar(conn, id_objetivo=str(id_garante))
        response.headers["Cache-Control"] = "no-store"
        return Garante.model_validate(dict(fila))


@router.post(
    "/garantes/{idGarante}/bienes",
    operation_id="CRE22",
    status_code=201,
    openapi_extra={"x-roles": ROLES},
)
def agregar_bien(
    idGarante: IdGarante,
    datos: GaranteBienCreate,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
) -> BienRegistrado:
    agencia = agencia_de_consulta(usuario, None)
    actor = exigir_id_interno(usuario.interno())
    with (
        auditar(
            "CRE_GARANTE_BIEN_REGISTRADO",
            "Credito.GaranteBien",
            usuario,
            ip_cliente(request.scope),
            "registro de bien de garante",
        ) as evento,
        conn.begin(),
    ):
        datos.validar_escritura()
        if (
            conn.execute(
                garantes._GARANTE, {"garante": idGarante, "agencia": agencia}
            ).first()
            is None
        ):
            raise problema(404, "GARANTE_NO_ENCONTRADO", "El garante no existe.")
        id_bien = conn.execute(
            text("""
            INSERT Credito.GaranteBien (IdGarante,TipoBien,Descripcion,ValorAvaluo,Gravamen,TieneEscritura,
                NumeroEscritura,Notaria,FechaEscritura,RegistroPropiedad,RegistradoPor)
            OUTPUT INSERTED.IdGaranteBien
            VALUES (:garante,:tipo_bien,:descripcion,:valor_avaluo,:gravamen,:tiene_escritura,
                :numero_escritura,:notaria,:fecha_escritura,:registro_propiedad,:actor)
        """),
            {**datos.model_dump(), "garante": idGarante, "actor": actor},
        ).scalar_one()
        evento.confirmar(conn, id_objetivo=str(id_bien))
        return BienRegistrado(id_garante_bien=id_bien)


@router.post(
    "/solicitudes/{idSolicitud}/garantes",
    operation_id="CRE23",
    status_code=204,
    openapi_extra={"x-roles": ROLES},
)
def vincular(
    idSolicitud: solicitudes_api.IdSolicitud,
    datos: VincularGaranteRequest,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> None:
    agencia = agencia_de_consulta(usuario, None)
    with (
        auditar(
            "CRE_GARANTE_VINCULADO",
            "Credito.CreditoSolicitud",
            usuario,
            ip_cliente(request.scope),
            "vinculación de garante",
        ) as evento,
        conn.begin(),
    ):
        solicitudes_api.detalle(idSolicitud, conn, usuario, response)
        garantes.vincular(conn, idSolicitud, datos.id_garante, agencia)
        evento.confirmar(
            conn, id_objetivo=str(idSolicitud), cambios={"idGarante": datos.id_garante}
        )
