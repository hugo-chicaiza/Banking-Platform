"""API de pagos de cuota por débito solicitado del cliente (E9-09)."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from pydantic import Field
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.creditos import pagos

router = APIRouter(
    prefix="/creditos",
    tags=["creditos"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)
Db = Annotated[Connection, Depends(cooperativa)]
IdCredito = Annotated[int, Path(gt=0, le=9223372036854775807)]


class PagoRequest(CamelModel):
    id_cuenta_origen: int = Field(gt=0, le=9223372036854775807)
    monto: Decimal = Field(gt=0, max_digits=18, decimal_places=2)


class AplicacionPago(CamelModel):
    id_cuota: int
    numero_cuota: int
    capital: Decimal
    interes: Decimal
    seguros: Decimal
    impuestos: Decimal
    mora: Decimal
    total: Decimal


class PagoResponse(CamelModel):
    id_credito: int
    id_transaccion: int
    numero_comprobante: str
    estado: str
    monto: Decimal
    repetida: bool
    aplicaciones: list[AplicacionPago]


@router.post(
    "/{idCredito}/pagos",
    response_model=PagoResponse,
    status_code=201,
    operation_id="CREPagoCuota",
    dependencies=[
        Depends(require_roles("CAJERO")),
        Depends(require_permiso("cre-pago")),
    ],
    openapi_extra={"x-roles": ["CAJERO"]},
)
def pagar_cuota(
    idCredito: IdCredito,
    datos: PagoRequest,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=8, max_length=30)
    ],
) -> PagoResponse:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    with conn.begin():
        canal = conn.execute(
            text(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'"
            )
        ).scalar_one_or_none()
    if canal is None:
        raise problema(409, "CANAL_NO_DISPONIBLE", "El canal SIS no está configurado.")
    resultado, repetida = pagos.ejecutar_pago(
        conn,
        id_credito=idCredito,
        id_cuenta_origen=datos.id_cuenta_origen,
        agencia=agencia,
        monto=datos.monto,
        clave=idempotency_key,
        canal=int(canal),
        pais="ECU",
        usuario=usuario,
        actor=actor,
        ip=ip_cliente(request.scope),
    )
    with conn.begin():
        aplicaciones = (
            conn.execute(
                text("""
            SELECT p.IdCuota AS id_cuota,q.Numero AS numero_cuota,p.Capital AS capital,
                   p.Interes AS interes,p.TotalSeguros AS seguros,
                   p.TotalImpuestos AS impuestos,p.RecargoMora AS mora,
                   p.TotalPagado AS total
            FROM Credito.CreditoCuotaPago p
            JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
            WHERE p.IdTransaccion=:transaccion AND q.IdCredito=:credito
            ORDER BY q.Numero
        """),
                {"transaccion": resultado.id_transaccion, "credito": idCredito},
            )
            .mappings()
            .all()
        )
    if not aplicaciones:
        raise problema(
            503, "PAGO_NO_RECUPERABLE", "No se pudo recuperar la aplicación del pago."
        )
    response.headers["Cache-Control"] = "no-store"
    return PagoResponse(
        id_credito=idCredito,
        id_transaccion=resultado.id_transaccion,
        numero_comprobante=resultado.numero_comprobante,
        estado=resultado.estado,
        monto=resultado.monto,
        repetida=repetida,
        aplicaciones=[
            AplicacionPago.model_validate(dict(fila)) for fila in aplicaciones
        ],
    )
