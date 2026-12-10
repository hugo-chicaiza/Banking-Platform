"""API de pagos de cuota por débito solicitado del cliente (E9-09)."""

from datetime import date
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from pydantic import ConfigDict, Field, field_serializer, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.documentos.servicio import ErrorDocumento, obtener_servicio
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
from app.modules.caja import service as caja
from app.modules.caja.schemas import (
    DeclaracionOrigenFondos,
    DepositanteVentanilla,
    DepositoVentanilla,
    DesgloseLista,
    SeriesBilletesRequest,
)
from app.modules.creditos import abono, configuracion, pagos, plan_pdf
from app.modules.creditos.liquidacion import LiquidacionFecha
from app.modules.creditos.schemas import CuotaSimulada
from app.modules.parametros.funciones import funcion_pendiente
from app.modules.transacciones import catalogo_operacion, idempotencia
from app.modules.transacciones.contabilidad_ventanilla import dependencias_deposito
from app.modules.transacciones.dependencias import DependenciasOperacion
from app.modules.transacciones.sistema import ResultadoSistema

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
    tipo: Literal["Cuota", "Cancelacion", "AbonoCapital"] = "Cuota"
    modalidad: abono.ModalidadAbono | None = None
    huella_plan: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def verificar_abono(self) -> "PagoRequest":
        if self.tipo == "AbonoCapital":
            if self.modalidad is None or self.huella_plan is None:
                raise ValueError(
                    "El abono requiere modalidad y una cotización vigente."
                )
        elif self.modalidad is not None or self.huella_plan is not None:
            raise ValueError("La modalidad y cotización solo corresponden al abono.")
        return self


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
    version_plan: int | None = Field(
        default=None, exclude_if=lambda version: version is None
    )


class DatosPagoEfectivo(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_cuenta_origen: int = Field(gt=0, le=2147483647)
    monto: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    desglose: DesgloseLista
    depositante: DepositanteVentanilla | None = None
    declaracion_origen_fondos: DeclaracionOrigenFondos | None = None
    piezas: list[SeriesBilletesRequest] = Field(default_factory=list, max_length=30)


class _DepositoPagoCredito(DepositoVentanilla):
    # peticion_estable incluye las piezas en la huella de ventanilla. Los cobros
    # sin series conservan la huella con la que se registraron antes del cambio.
    piezas: list[SeriesBilletesRequest] = Field(
        default_factory=list, exclude_if=lambda piezas: not piezas
    )

    @field_serializer("piezas", when_used="json")
    def serializar_piezas(self, piezas: list[SeriesBilletesRequest]) -> list[dict]:
        return [
            {
                **pieza.model_dump(mode="json"),
                "series": sorted(serie.upper() for serie in pieza.series),
            }
            for pieza in sorted(piezas, key=lambda pieza: pieza.id_denominacion)
        ]


class CancelacionEfectivo(DatosPagoEfectivo):
    id_jornada: int = Field(gt=0, le=9223372036854775807)


class PagoEfectivoResponse(PagoResponse):
    id_deposito_efectivo: int


class AbonoHistorico(CamelModel):
    id_transaccion: int
    fecha: date
    monto: Decimal
    modalidad: abono.ModalidadAbono
    motivo: str
    version_plan: int
    reversado_desde: date | None


def _exigir_credito_en_agencia(conn: Connection, credito: int, agencia: str) -> None:
    encontrada = conn.execute(
        text(
            "SELECT 1 FROM Credito.Credito WHERE IdCredito=:credito AND IdAgencia=:agencia"
        ),
        {"credito": credito, "agencia": agencia},
    ).scalar_one_or_none()
    if encontrada is None:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")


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


class VistaAbono(CamelModel):
    fecha_corte: date
    version_anterior: int
    modalidad: abono.ModalidadAbono
    monto: Decimal
    huella_plan: str
    anterior: list[CuotaSimulada]
    nuevo: list[CuotaSimulada]


@router.get(
    "/{idCredito}/pagos/abono/previsualizacion",
    operation_id="CREPrevisualizarAbono",
    dependencies=_ACCESO_COBRO,
)
def previsualizar_abono(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    id_cuenta_origen: Annotated[
        int, Query(alias="idCuentaOrigen", gt=0, le=9223372036854775807)
    ],
    monto: Annotated[Decimal, Query(gt=0, max_digits=18, decimal_places=2)],
    modalidad: abono.ModalidadAbono,
) -> VistaAbono:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        revision, _ = pagos.preparar_abono(
            conn,
            idCredito,
            id_cuenta_origen,
            agencia,
            configuracion.fecha_contable(conn),
            monto,
            modalidad,
        )
    response.headers["Cache-Control"] = "no-store"
    return VistaAbono(
        fecha_corte=revision.fecha,
        version_anterior=revision.version_anterior,
        modalidad=modalidad,
        monto=monto,
        huella_plan=revision.huella,
        anterior=revision.anterior,
        nuevo=revision.nuevo.plan,
    )


@router.get(
    "/{idCredito}/pagos/abonos",
    operation_id="CREConsultarAbonos",
    dependencies=_ACCESO_COBRO,
)
def historial_abonos(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> list[AbonoHistorico]:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    _exigir_credito_en_agencia(conn, idCredito, agencia)
    filas = (
        conn.execute(
            text("""
        SELECT TOP (100) a.IdTransaccion AS id_transaccion,a.VigenteDesde AS fecha,
            t.Monto AS monto,a.Modalidad AS modalidad,a.Motivo AS motivo,
            a.VersionPlan AS version_plan,a.ReversadoDesde AS reversado_desde
        FROM Credito.CreditoAbonoPlan a JOIN Transacciones.Transaccion t
          ON t.IdTransaccion=a.IdTransaccion
        WHERE a.IdCredito=:credito ORDER BY a.IdTransaccion DESC
    """),
            {"credito": idCredito},
        )
        .mappings()
        .all()
    )
    response.headers["Cache-Control"] = "no-store"
    return [AbonoHistorico.model_validate(dict(fila)) for fila in filas]


@router.get(
    "/{idCredito}/pagos/abonos/{version}/plan",
    operation_id="CREPlanAbonoPDF",
    dependencies=_ACCESO_COBRO,
    responses={**RESPUESTAS_ERROR, **respuestas_pdf("Plan de amortización del abono")},
)
def descargar_plan_abono(
    idCredito: IdCredito,
    version: Annotated[int, Path(gt=0, le=32767)],
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with (
        auditar(
            "CRE_PLAN_DESCARGADO",
            "Credito.Credito",
            usuario,
            ip_cliente(request.scope),
            "Descarga de plan por abono a capital",
            str(idCredito),
        ) as evento,
        conn.begin(),
    ):
        _exigir_credito_en_agencia(conn, idCredito, agencia)
        fila = conn.execute(
            text("""
            SELECT d.ClaveDocumento,d.HashSha256 FROM Credito.CreditoAbonoPlan a
            JOIN Credito.CreditoPlanDocumento d
              ON d.IdSolicitud=a.IdSolicitud AND d.VersionPlan=a.VersionPlan
            WHERE a.IdCredito=:credito AND a.VersionPlan=:version
        """),
            {"credito": idCredito, "version": version},
        ).one_or_none()
        if fila is None:
            raise problema(404, "PLAN_NO_ENCONTRADO", "El plan no existe.")
        try:
            pdf = plan_pdf.leer_plan_pdf(
                obtener_servicio(), fila.ClaveDocumento, bytes(fila.HashSha256)
            )
        except ErrorDocumento as exc:
            raise problema(
                503, "PLAN_NO_DISPONIBLE", "No se pudo verificar el plan."
            ) from exc
        evento.confirmar(conn, cambios={"version": version})
    return respuesta_pdf(pdf.contenido, f"plan-credito-{idCredito}-v{version}.pdf")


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
        opcion_abono=(datos.modalidad, datos.huella_plan)
        if datos.modalidad is not None and datos.huella_plan is not None
        else None,
    )
    return _respuesta_pago(conn, idCredito, resultado, repetida, response)


@router.post(
    "/{idCredito}/pagos/cancelacion/efectivo",
    status_code=201,
    operation_id="CRECancelarEnEfectivo",
    dependencies=_ACCESO_COBRO,
)
def cancelar_efectivo(
    idCredito: IdCredito,
    datos: CancelacionEfectivo,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=8, max_length=30)
    ],
    deps: Annotated[DependenciasOperacion, Depends(dependencias_deposito)],
) -> PagoEfectivoResponse:
    return cobrar_en_efectivo(
        idCredito,
        datos,
        conn,
        usuario,
        request,
        response,
        idempotency_key,
        deps,
        cancelacion=True,
    )


def _validar_series_efectivo(
    deposito: _DepositoPagoCredito, denominaciones: list[int] | None
) -> None:
    exigidas = set(denominaciones or ())
    esperadas = {
        pieza.id_denominacion: pieza.cantidad
        for pieza in deposito.desglose or ()
        if pieza.id_denominacion in exigidas
    }
    declaradas = {
        pieza.id_denominacion: pieza.cantidad_declarada for pieza in deposito.piezas
    }
    series = [serie.upper() for pieza in deposito.piezas for serie in pieza.series]
    if (
        declaradas != esperadas
        or len(deposito.piezas) != len(esperadas)
        or len(series) != len(set(series))
    ):
        raise problema(
            409,
            "SERIES_EFECTIVO_NO_COINCIDEN",
            "Indique una serie distinta por cada billete que la requiera en el desglose.",
        )


def cobrar_en_efectivo(
    id_credito: int,
    datos: CancelacionEfectivo,
    conn: Connection,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
    idempotency_key: str,
    deps: DependenciasOperacion,
    *,
    cancelacion: bool,
) -> PagoEfectivoResponse:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    if not idempotency_key.isascii():
        raise problema(
            422, "CLAVE_IDEMPOTENCIA_INVALIDA", "La clave idempotente no es válida."
        )
    if datos.declaracion_origen_fondos and datos.depositante is None:
        raise problema(
            422,
            "DEPOSITANTE_REQUERIDO",
            "Identifique a quien declara el origen de los fondos.",
        )
    operacion = "CRE-EFECTIVO" if cancelacion else "CRE-CUOTA-EFECTIVO"
    clave = sha256(
        f"{operacion}:{id_credito}:{actor}:{idempotency_key}".encode()
    ).hexdigest()[:12]
    deposito = _DepositoPagoCredito(
        id_cuenta=datos.id_cuenta_origen,
        monto=datos.monto,
        registro_unico=clave,
        desglose=datos.desglose,
        depositante=datos.depositante,
        declaracion_origen_fondos=datos.declaracion_origen_fondos,
        piezas=datos.piezas,
    )
    ip = ip_cliente(request.scope)
    with funcion_pendiente("FUNCION_CAJA_DEPOSITO", conn, usuario), conn.begin():
        canal = conn.execute(
            text(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'"
            )
        ).scalar_one_or_none()
        if canal is None:
            raise problema(
                409, "CANAL_NO_DISPONIBLE", "El canal SIS no está configurado."
            )
        ingreso, ingreso_repetido = caja.operacion_ventanilla(
            conn,
            usuario,
            actor,
            datos.id_jornada,
            deposito,
            ip,
            deps,
            "Deposito",
            transaccion_compartida=True,
        )
        if ingreso.comision:
            raise problema(
                409,
                "CANCELACION_EFECTIVO_NO_CONFIRMABLE",
                "El cobro requiere un depósito exacto y sin comisiones.",
            )
        if not ingreso_repetido:
            _validar_series_efectivo(deposito, ingreso.denominaciones_con_serie)
            for pieza in deposito.piezas:
                caja.registrar_series(
                    conn,
                    usuario,
                    actor,
                    ingreso.id_transaccion,
                    pieza,
                    ip,
                    transaccion_compartida=True,
                )
        resultado, repetida = pagos.ejecutar_pago(
            conn,
            id_credito=id_credito,
            id_cuenta_origen=datos.id_cuenta_origen,
            agencia=agencia,
            monto=datos.monto,
            clave=idempotency_key,
            canal=int(canal),
            pais=catalogo_operacion.pais_agencia(conn, agencia),
            usuario=usuario,
            actor=actor,
            ip=ip,
            cancelacion=cancelacion,
            id_deposito_efectivo=ingreso.id_transaccion,
        )
        if repetida != ingreso_repetido:
            raise idempotencia.reutilizada()
        if not repetida:
            conn.execute(
                text("""
                INSERT Credito.CreditoCancelacionEfectivo(IdPago,IdDeposito,IdCredito)
                VALUES(:pago,:deposito,:credito)
            """),
                {
                    "pago": resultado.id_transaccion,
                    "deposito": ingreso.id_transaccion,
                    "credito": id_credito,
                },
            )
    pago = _respuesta_pago(conn, id_credito, resultado, repetida, response)
    return PagoEfectivoResponse(
        **pago.model_dump(), id_deposito_efectivo=ingreso.id_transaccion
    )


def _respuesta_pago(
    conn: Connection,
    id_credito: int,
    resultado: ResultadoSistema,
    repetida: bool,
    response: Response,
) -> PagoResponse:
    with conn.begin():
        aplicaciones = (
            conn.execute(
                text("""
            SELECT p.IdCuota AS id_cuota,q.Numero AS numero_cuota,p.Capital AS capital,
                   p.Interes AS interes,p.TotalSeguros AS seguros,
                   p.TotalImpuestos AS impuestos,p.RecargoMora AS mora,
                   p.TotalPagado AS total,c.Estado AS estado_credito,ab.VersionPlan AS version_plan
            FROM Credito.CreditoCuotaPago p
            JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
            JOIN Credito.Credito c ON c.IdCredito=q.IdCredito
            LEFT JOIN Credito.CreditoAbonoPlan ab
              ON ab.IdTransaccion=p.IdTransaccion AND ab.IdCredito=q.IdCredito
            WHERE p.IdTransaccion=:transaccion AND q.IdCredito=:credito
            ORDER BY q.Numero
        """),
                {"transaccion": resultado.id_transaccion, "credito": id_credito},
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
        id_credito=id_credito,
        id_transaccion=resultado.id_transaccion,
        numero_comprobante=resultado.numero_comprobante,
        estado=resultado.estado,
        monto=resultado.monto,
        repetida=repetida,
        aplicaciones=[
            AplicacionPago.model_validate(dict(fila)) for fila in aplicaciones
        ],
        credito_cancelado=aplicaciones[0]["estado_credito"] == "Cancelado",
        version_plan=aplicaciones[0].get("version_plan"),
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
