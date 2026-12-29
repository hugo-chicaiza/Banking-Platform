"""Campos no personales de bienes de garantes, bajo el mismo alcance de Crédito."""

from typing import Annotated

from fastapi import APIRouter, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario, UsuarioActual
from app.core.security.operador import agencia_de_consulta, auditar
from app.modules.creditos.solicitudes_api import Db
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    CampoVista,
    cargar_campos,
    exigir_esquema,
    guardar_valores,
    presentar_campos,
)

router = APIRouter()
ROLES = ("ASESOR", "ADMIN")
Id = Annotated[int, Path(gt=0, le=2_147_483_647)]


class Bien(CamelModel):
    id_garante_bien: int
    tipo_bien: str


_BIENES = text("""
    SELECT b.IdGaranteBien AS id_garante_bien, b.TipoBien AS tipo_bien
    FROM Credito.GaranteBien b
    JOIN Credito.Garante g ON g.IdEntidad=b.IdEntidad AND g.IdGarante=b.IdGarante
    LEFT JOIN Clientes.Cliente c ON c.IdEntidad=g.IdEntidad AND c.IdCliente=g.IdCliente
    WHERE b.IdEntidad=:entidad AND b.IdGarante=:garante
      AND (CAST(:agencia AS char(3)) IS NULL
           OR COALESCE(g.IdAgenciaRegistro,c.IdAgenciaRegistro)=:agencia)
    ORDER BY b.IdGaranteBien DESC
""")
_CONSULTAR = text("""
    SELECT 1 FROM Credito.GaranteBien b WITH (HOLDLOCK)
    JOIN Credito.Garante g WITH (HOLDLOCK) ON g.IdEntidad=b.IdEntidad AND g.IdGarante=b.IdGarante
    LEFT JOIN Clientes.Cliente c WITH (HOLDLOCK)
        ON c.IdEntidad=g.IdEntidad AND c.IdCliente=g.IdCliente
    WHERE b.IdEntidad=:entidad AND b.IdGaranteBien=:bien
      AND (CAST(:agencia AS char(3)) IS NULL
           OR COALESCE(g.IdAgenciaRegistro,c.IdAgenciaRegistro)=:agencia)
""")
_BLOQUEAR = text("""
    SELECT 1 FROM Credito.GaranteBien b WITH (UPDLOCK,HOLDLOCK)
    JOIN Credito.Garante g WITH (HOLDLOCK) ON g.IdEntidad=b.IdEntidad AND g.IdGarante=b.IdGarante
    LEFT JOIN Clientes.Cliente c WITH (HOLDLOCK)
        ON c.IdEntidad=g.IdEntidad AND c.IdCliente=g.IdCliente
    WHERE b.IdEntidad=:entidad AND b.IdGaranteBien=:bien
      AND (CAST(:agencia AS char(3)) IS NULL
           OR COALESCE(g.IdAgenciaRegistro,c.IdAgenciaRegistro)=:agencia)
""")


def _contexto(
    conn: Connection, id_bien: int, usuario: Usuario, *, bloquear: bool
) -> dict[str, int | str]:
    entidad = entidad_sesion()
    valores = {
        "entidad": entidad,
        "bien": id_bien,
        "agencia": agencia_de_consulta(usuario, None),
    }
    if conn.execute(_BLOQUEAR if bloquear else _CONSULTAR, valores).scalar() is None:
        raise problema(
            404, "GARANTIA_NO_ENCONTRADA", "No se encontró el bien de garantía."
        )
    exigir_esquema(conn)
    return {"entidad": entidad, "ambito": "GARANTIA", "recurso": str(id_bien)}


@router.get("/garantes/{idGarante}/bienes", openapi_extra={"x-roles": ROLES})
def listar_bienes(
    idGarante: Id, usuario: UsuarioActual, conn: Db, response: Response
) -> list[Bien]:
    valores = {
        "entidad": entidad_sesion(),
        "garante": idGarante,
        "agencia": agencia_de_consulta(usuario, None),
    }
    response.headers["Cache-Control"] = "no-store"
    return [
        Bien.model_validate(fila) for fila in conn.execute(_BIENES, valores).mappings()
    ]


@router.get(
    "/bienes-garantia/{idBien}/campos-adicionales", openapi_extra={"x-roles": ROLES}
)
def consultar(
    idBien: Id, usuario: UsuarioActual, conn: Db, response: Response
) -> list[CampoVista]:
    datos = _contexto(conn, idBien, usuario, bloquear=False)
    response.headers["Cache-Control"] = "no-store"
    return presentar_campos(
        cargar_campos(conn, datos, incluir_personales=False),
        frozenset(usuario.roles),
        True,
    )


@router.put(
    "/bienes-garantia/{idBien}/campos-adicionales",
    status_code=204,
    openapi_extra={"x-roles": ROLES},
)
def guardar(
    idBien: Id,
    entrada: CamposEntrada,
    request: Request,
    usuario: UsuarioActual,
    conn: Db,
) -> Response:
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos adicionales de un bien de garantía",
            id_registro=str(idBien),
        ) as auditado,
        conn.begin(),
    ):
        datos = _contexto(conn, idBien, usuario, bloquear=True)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, incluir_personales=False),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"ambito": "GARANTIA", "claves": claves})
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
