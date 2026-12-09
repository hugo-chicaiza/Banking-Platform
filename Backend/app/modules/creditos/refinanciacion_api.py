"""Cotización de refinanciación o reestructuración con alcance de agencia."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from pydantic import ConfigDict, Field
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso
from app.core.security.operador import exigir_agencia, exigir_agencia_autorizada
from app.modules.creditos import configuracion, refinanciacion
from app.modules.creditos.schemas import Simulacion

router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
)


class EntradaCotizacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    tipo: refinanciacion.TipoRevision
    plazo_meses: int = Field(gt=0, le=600)
    capitalizar_interes: bool = False


class CotizacionRefinanciacion(CamelModel):
    id_situacion: int
    saldo_capital: Decimal
    interes_capitalizado: Decimal
    plan: Simulacion


@router.post(
    "/{idCredito}/refinanciaciones/cotizacion", operation_id="CRECotizarRefinanciacion"
)
def cotizacion(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: EntradaCotizacion,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
) -> CotizacionRefinanciacion:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        propuesta = refinanciacion.cotizar(
            conn,
            credito=idCredito,
            agencia=agencia,
            fecha=configuracion.fecha_contable(conn),
            tipo=payload.tipo,
            plazo=payload.plazo_meses,
            capitalizar_interes=payload.capitalizar_interes,
        )
    return CotizacionRefinanciacion(
        id_situacion=propuesta.situacion,
        saldo_capital=propuesta.saldo_capital,
        interes_capitalizado=propuesta.interes_capitalizado,
        plan=propuesta.plan,
    )
