"""HTTP contract for E1-11."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.auth.agencias import exigir_matriz
from app.modules.parametros import feriados, limites
from app.modules.parametros.service import hoy

router = APIRouter(route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR)
Db = Annotated[Connection, Depends(cooperativa)]
Anio = Annotated[int, Query(ge=1, le=9999)]
IdParametro = Annotated[int, Path(gt=0, le=2147483647)]
_LECTURA = [Depends(require_roles("ADMIN", "SUPERVISOR", "ASESOR"))]
_ESCRITURA = [
    Depends(require_roles("ADMIN")),
    Depends(exigir_matriz),
    Depends(solo_parametros()),
]


@router.get(
    "/feriados",
    dependencies=[*_LECTURA, Depends(solo_parametros("anio", "incluirAnulados"))],
)
def consultar_feriados(
    conn: Db,
    anio: Anio,
    incluir_anulados: Annotated[bool, Query(alias="incluirAnulados")] = False,
) -> list[feriados.Feriado]:
    return feriados.listar(conn, anio, incluir_anulados)


@router.get(
    "/feriados/habilidad",
    dependencies=[*_LECTURA, Depends(solo_parametros("fecha", "idCiudad"))],
)
def consultar_habilidad(
    conn: Db,
    fecha: date,
    id_ciudad: Annotated[
        int | None, Query(alias="idCiudad", gt=0, le=2147483647)
    ] = None,
) -> dict[str, bool]:
    return {"esHabil": feriados.es_habil(conn, fecha, id_ciudad)}


@router.post("/feriados", status_code=201, dependencies=_ESCRITURA)
def crear_feriado(
    conn: Db, usuario: UsuarioActual, request: Request, datos: feriados.FeriadoEntrada
) -> feriados.Feriado:
    return feriados.guardar(conn, usuario, ip_cliente(request.scope), datos)


@router.patch("/feriados/{id_feriado}", dependencies=_ESCRITURA)
def editar_feriado(
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    id_feriado: IdParametro,
    datos: feriados.FeriadoParche,
) -> feriados.Feriado:
    return feriados.guardar(conn, usuario, ip_cliente(request.scope), datos, id_feriado)


@router.delete("/feriados/{id_feriado}", dependencies=_ESCRITURA)
def anular_feriado(
    conn: Db, usuario: UsuarioActual, request: Request, id_feriado: IdParametro
) -> feriados.Feriado:
    return feriados.guardar(conn, usuario, ip_cliente(request.scope), None, id_feriado)


@router.get(
    "/limites-operacion",
    dependencies=[*_LECTURA, Depends(solo_parametros("idAgencia"))],
)
def consultar_limites(
    conn: Db,
    usuario: UsuarioActual,
    id_agencia: Annotated[
        str | None, Query(alias="idAgencia", pattern=r"^[0-9]{3}$")
    ] = None,
) -> list[limites.Limite]:
    from app.core.security.operador import agencia_de_consulta

    return limites.listar(conn, agencia_de_consulta(usuario, id_agencia))


def _solicitar(
    usuario: UsuarioActual, request: Request, datos: limites.Propuesta
) -> SolicitudAceptada:
    actor = aprobaciones.actual(usuario)
    aprobaciones.alcance_operativo(actor, usuario, datos.datos.id_agencia)
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        limites.OPERACION.codigo,
        limites.objetivo_de(datos),
        datos.model_dump(mode="json"),
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.post("/limites-operacion", status_code=202, dependencies=_ESCRITURA)
def crear_limite(
    usuario: UsuarioActual, request: Request, datos: limites.LimiteEntrada
) -> SolicitudAceptada:
    return _solicitar(usuario, request, limites.Propuesta(datos=datos))


@router.patch(
    "/limites-operacion/{id_limite}", status_code=202, dependencies=_ESCRITURA
)
def editar_limite(
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    id_limite: IdParametro,
    datos: limites.LimiteParche,
) -> SolicitudAceptada:
    propuesta = limites.proponer_parche(conn, id_limite, datos)
    conn.rollback()
    return _solicitar(usuario, request, propuesta)
