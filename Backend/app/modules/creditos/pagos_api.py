"""API de pagos de cuota por débito solicitado del cliente (E9-09)."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.pdf.documento import DocumentoPdf
from app.core.pdf.institucion import institucion_actual
from app.core.pdf.respuesta import respuesta_pdf, respuestas_pdf
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.creditos import configuracion, pagos
from app.modules.creditos.liquidacion import LiquidacionFecha

router = APIRouter(
    prefix="/creditos",
    tags=["creditos"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)
Db = Annotated[Connection, Depends(cooperativa)]
IdCredito = Annotated[int, Path(gt=0, le=9223372036854775807)]


class PagoRequest(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_cuenta_origen: int = Field(gt=0, le=9223372036854775807)
    monto: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    tipo: Literal["Cuota", "Cancelacion"] = "Cuota"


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
    credito_cancelado: bool


class VistaPago(CamelModel):
    fecha_contable: date
    total_exigible: Decimal
    aplicaciones: list[AplicacionPago]


_ACCESO_COBRO = [
    Depends(require_roles("CAJERO")),
    Depends(require_permiso("cre-pago")),
]


@router.get(
    "/{idCredito}/pagos/previsualizacion",
    response_model=VistaPago,
    operation_id="CREPrevisualizarPagoCuota",
    dependencies=_ACCESO_COBRO,
    openapi_extra={"x-roles": ["CAJERO"]},
)
def previsualizar(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    id_cuenta_origen: Annotated[
        int, Query(alias="idCuentaOrigen", gt=0, le=9223372036854775807)
    ],
    monto: Annotated[Decimal, Query(gt=0, max_digits=18, decimal_places=2)],
) -> VistaPago:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        fecha = configuracion.fecha_contable(conn)
        total, aplicacion = pagos.previsualizar_pago(
            conn,
            id_credito=idCredito,
            id_cuenta_origen=id_cuenta_origen,
            agencia=agencia,
            monto=monto,
            fecha=fecha,
        )
    response.headers["Cache-Control"] = "no-store"
    return VistaPago(
        fecha_contable=fecha,
        total_exigible=total,
        aplicaciones=[
            AplicacionPago(
                id_cuota=fila.id_cuota,
                numero_cuota=fila.numero,
                capital=fila.capital,
                interes=fila.interes,
                seguros=fila.seguros,
                impuestos=fila.impuestos,
                mora=fila.recargo_mora,
                total=fila.total,
            )
            for fila in aplicacion
        ],
    )


class VistaCancelacion(LiquidacionFecha):
    aplicaciones: list[AplicacionPago]


@router.get(
    "/{idCredito}/pagos/cancelacion/previsualizacion",
    operation_id="CREPrevisualizarCancelacion",
    dependencies=_ACCESO_COBRO,
    openapi_extra={"x-roles": ["CAJERO"]},
)
def previsualizar_cancelacion(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    id_cuenta_origen: Annotated[
        int, Query(alias="idCuentaOrigen", gt=0, le=9223372036854775807)
    ],
) -> VistaCancelacion:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        fecha = configuracion.fecha_contable(conn)
        liquidacion, orden = pagos.preparar_cancelacion_total(
            conn,
            id_credito=idCredito,
            id_cuenta_origen=id_cuenta_origen,
            agencia=agencia,
            fecha=fecha,
        )
    response.headers["Cache-Control"] = "no-store"
    return VistaCancelacion(
        **liquidacion.model_dump(),
        aplicaciones=[
            AplicacionPago(
                id_cuota=fila.id_cuota,
                numero_cuota=fila.numero,
                capital=fila.capital,
                interes=fila.interes,
                seguros=fila.seguros,
                impuestos=fila.impuestos,
                mora=fila.recargo_mora,
                total=fila.total,
            )
            for fila in orden.cuotas
        ],
    )


@router.post(
    "/{idCredito}/pagos",
    response_model=PagoResponse,
    status_code=201,
    operation_id="CREPagoCuota",
    dependencies=_ACCESO_COBRO,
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
        cancelacion=datos.tipo == "Cancelacion",
    )
    with conn.begin():
        aplicaciones = (
            conn.execute(
                text("""
            SELECT p.IdCuota AS id_cuota,q.Numero AS numero_cuota,p.Capital AS capital,
                   p.Interes AS interes,p.TotalSeguros AS seguros,
                   p.TotalImpuestos AS impuestos,p.RecargoMora AS mora,
                   p.TotalPagado AS total,c.Estado AS estado_credito
            FROM Credito.CreditoCuotaPago p
            JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
            JOIN Credito.Credito c ON c.IdCredito=q.IdCredito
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
    if repetida:
        response.headers["Idempotent-Replay"] = "true"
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
        credito_cancelado=aplicaciones[0]["estado_credito"] == "Cancelado",
    )


@router.get(
    "/{idCredito}/certificado-cancelacion",
    operation_id="CRECertificadoCancelacion",
    dependencies=_ACCESO_COBRO,
    responses={
        **RESPUESTAS_ERROR,
        **respuestas_pdf("Certificado de cancelación de crédito"),
    },
    openapi_extra={"x-roles": ["CAJERO"]},
)
def certificado_cancelacion(
    idCredito: IdCredito, conn: Db, usuario: UsuarioActual, request: Request
) -> Response:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    exigir_id_interno(usuario.interno())
    with (
        auditar(
            "CRE_CERTIFICADO_CANCELACION",
            "Credito.Credito",
            usuario,
            ip_cliente(request.scope),
            "Consulta de certificado de cancelación",
            str(idCredito),
        ) as evento,
        conn.begin(),
    ):
        fila = (
            conn.execute(
                text("""
                SELECT c.NumeroCredito,c.Estado,c.FechaCancelacion,c.CapitalPendiente,
                       cl.Nombres,cl.Apellidos,cl.RazonSocial
                FROM Credito.Credito c WITH (HOLDLOCK)
                JOIN Clientes.Cliente cl ON cl.IdCliente=c.IdCliente
                WHERE c.IdCredito=:credito AND c.IdAgencia=:agencia
            """),
                {"credito": idCredito, "agencia": agencia},
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
        if (
            fila["Estado"] != "Cancelado"
            or fila["FechaCancelacion"] is None
            or fila["CapitalPendiente"] != 0
        ):
            raise problema(
                409, "CREDITO_NO_CANCELADO", "El crédito todavía no está cancelado."
            )
        titular = fila["RazonSocial"] or " ".join(
            valor for valor in (fila["Nombres"], fila["Apellidos"]) if valor
        )
        documento = DocumentoPdf(
            "Certificado de cancelación de crédito",
            institucion=institucion_actual(conn),
            generado_por=usuario.nombre,
        )
        documento.titulo("Certificado de cancelación de crédito")
        documento.parrafo(
            "Se certifica que el crédito identificado a continuación fue cancelado."
        )
        documento.campos(
            [
                ("Titular", titular),
                ("Número de crédito", fila["NumeroCredito"]),
                ("Fecha de cancelación", fila["FechaCancelacion"].isoformat()),
            ]
        )
        contenido = documento.contenido()
        evento.confirmar(conn)
    return respuesta_pdf(contenido, f"certificado-cancelacion-{idCredito}.pdf")
