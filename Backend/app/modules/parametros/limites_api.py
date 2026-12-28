"""E1-11 (#368): límites operativos institucionales.

Los feriados son de `feriados_api` (develop, #619); aquí solo se administran los límites que
aplica el autorizador de E7 (`usp_AutorizarOperacion`, capa institucional).
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection, text

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.auth.agencias import exigir_matriz
from app.modules.parametros import limites, limites_retiro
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


class AcumuladoRetiro(CamelModel):
    id_cliente: int
    acumulado_cuenta: Decimal
    acumulado_persona: Decimal


@router.get(
    "/limites-operacion/acumulado",
    dependencies=[
        Depends(require_roles("ADMIN")),
        Depends(exigir_matriz),
        Depends(solo_parametros("idCuenta", "idCliente", "fecha")),
    ],
)
def consultar_acumulado_retiro(
    conn: Db,
    id_cuenta: Annotated[int, Query(alias="idCuenta", gt=0, le=2147483647)],
    fecha: date,
    id_cliente: Annotated[
        int | None, Query(alias="idCliente", gt=0, le=2147483647)
    ] = None,
) -> AcumuladoRetiro:
    fila = conn.execute(
        text("""
            SELECT c.IdCliente AS titular, f.IdFechaContable
            FROM Cuentas.Cuenta AS c
            LEFT JOIN Contabilidad.FechaContable AS f ON f.IdEntidad = c.IdEntidad
                AND f.Fecha = :fecha
            WHERE c.IdCuenta = :cuenta
              AND (:cliente IS NULL OR EXISTS (
                  SELECT 1 FROM Clientes.Cliente AS p
                  WHERE p.IdEntidad = c.IdEntidad AND p.IdCliente = :cliente))
        """),
        {"cuenta": id_cuenta, "cliente": id_cliente, "fecha": fecha},
    ).one_or_none()
    if fila is None:
        raise problema(404, "REFERENCIA_NO_VALIDA", "No existe la cuenta o el cliente.")
    persona = id_cliente or fila.titular
    if fila.IdFechaContable is None:
        por_cuenta = por_persona = Decimal(0)
    else:
        por_cuenta, por_persona = limites_retiro.acumulado(
            conn, id_cuenta, persona, fila.IdFechaContable
        )
    return AcumuladoRetiro(
        id_cliente=persona, acumulado_cuenta=por_cuenta, acumulado_persona=por_persona
    )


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


@router.get(
    "/limites-operacion/grupos",
    dependencies=[*_LECTURA, Depends(solo_parametros())],
)
def consultar_grupos_limite() -> list[limites.GrupoLimite]:
    """Grupos que acepta `grupoId` en el alta y la edición de límites (E111_GRUPOS_WORKOS).

    Lista vacía: la institución todavía no vinculó grupos; los límites solo pueden ser
    por agencia o globales."""
    return limites.grupos_configurados()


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
