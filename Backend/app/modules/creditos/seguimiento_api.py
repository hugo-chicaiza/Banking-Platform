"""Consultas de seguimiento de créditos y exigible a una fecha (E9-10)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa, seguridad
from app.core.documentos.servicio import ErrorDocumento, obtener_servicio
from app.core.pdf import respuesta_pdf
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
)
from app.modules.creditos import plan_pdf
from app.modules.creditos.devengo_contractual import interes_del_periodo
from app.modules.creditos.trazabilidad import (
    EvidenciaOperacion,
    OperacionCredito,
    auditoria_decisiones,
    operaciones_credito,
)

router = APIRouter(
    prefix="/creditos",
    tags=["creditos"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("AUDITOR", "CONTADOR", "ADMIN"))],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdCredito = Annotated[int, Path(gt=0, le=9223372036854775807)]


class CuotaSeguimiento(CamelModel):
    id_cuota: int
    numero: int
    vencimiento: date
    capital: Decimal
    capital_abonado: Decimal
    interes: Decimal
    interes_pagado: Decimal
    seguros: Decimal
    seguros_pagados: Decimal
    impuestos: Decimal
    impuestos_pagados: Decimal
    estado: str


class PagoSeguimiento(CamelModel):
    id_transaccion: int
    fecha_pago: date
    monto: Decimal
    estado: str


class PeriodoMora(CamelModel):
    id_mora: int
    numero_cuota: int
    fecha_calculo: date
    capital_vencido: Decimal
    tasa_mora_anual: Decimal
    dias_mora: int
    recargo_mora: Decimal
    estado: str
    fecha_inicio_mora: date | None
    fecha_fin_mora: date | None
    fecha_liquidacion: datetime | None


class EventoSeguimiento(CamelModel):
    tipo: str
    fecha_utc: str
    referencia: str | None = None
    usuario_id: int | None = None
    nivel: int | None = None
    motivo: str | None = None
    auditoria: list[EvidenciaOperacion]
    estado_anterior: str | None = None
    estado_nuevo: str | None = None


class SeguimientoCredito(CamelModel):
    id_credito: int
    numero_credito: str
    id_solicitud: int
    id_cliente: int
    id_agencia: str
    id_subproducto: int
    monto_original: Decimal
    capital_pendiente: Decimal
    tasa_nominal_anual: Decimal
    estado: str
    estado_cartera: str
    condicion: str
    fecha_desembolso: date
    fecha_cancelacion: date | None
    cuotas: list[CuotaSeguimiento]
    pagos: list[PagoSeguimiento]
    historial: list[EventoSeguimiento]


class LiquidacionFecha(CamelModel):
    id_credito: int
    fecha_corte: date
    capital_pendiente: Decimal
    principal_vencido: Decimal
    interes_vencido: Decimal
    seguros_vencidos: Decimal
    impuestos_vencidos: Decimal
    mora_pendiente: Decimal
    total_exigible_vencido: Decimal
    interes_ordinario_no_vencido: Decimal
    total_cancelacion: Decimal
    incluye_interes_futuro: bool = False


class PlanExpediente(CamelModel):
    version: int
    fecha: date
    vigente: bool


class GaranteExpediente(CamelModel):
    id_garante: int
    nombre: str
    estado: str


class RetencionExpediente(CamelModel):
    monto: Decimal
    estado: str
    fecha_inicio: datetime | date
    fecha_fin: datetime | date | None


class FirmaExpediente(CamelModel):
    tipo: str
    version: int
    soporte: str


class ExpedienteCredito(CamelModel):
    planes: list[PlanExpediente]
    garantes: list[GaranteExpediente]
    retencion: RetencionExpediente | None
    firmas: list[FirmaExpediente]


class CreditoCliente(CamelModel):
    id_credito: int
    numero_credito: str
    estado: str
    capital_pendiente: Decimal
    titular: bool
    garante: bool


@router.get("/clientes/{idCliente}/cartera", operation_id="CREClienteCartera")
def obtener_cartera_cliente(
    idCliente: Annotated[int, Path(gt=0, le=2147483647)],
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> list[CreditoCliente]:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    filas = conn.execute(
        text("""
        SELECT c.IdCredito AS id_credito,c.NumeroCredito AS numero_credito,c.Estado AS estado,
               c.CapitalPendiente AS capital_pendiente,
               CAST(CASE WHEN c.IdCliente=:cliente THEN 1 ELSE 0 END AS bit) AS titular,
               CAST(relacion.Garante AS bit) AS garante
        FROM Credito.Credito c
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=c.IdSolicitud
        CROSS APPLY (SELECT CASE WHEN EXISTS(
            SELECT 1 FROM Credito.Garante g WHERE g.IdCliente=:cliente AND (
                EXISTS(SELECT 1 FROM Credito.CreditoGarante v WHERE v.IdSolicitud=s.IdSolicitud
                       AND v.IdGarante=g.IdGarante AND v.Estado='Activo')
                OR (g.IdGarante=s.IdGarante AND NOT EXISTS(
                    SELECT 1 FROM Credito.CreditoGarante v WHERE v.IdSolicitud=s.IdSolicitud
                           AND v.IdGarante=g.IdGarante))
            )
        ) THEN 1 ELSE 0 END AS Garante) relacion
        WHERE c.IdAgencia=:agencia AND (c.IdCliente=:cliente OR relacion.Garante=1)
        ORDER BY c.IdCredito DESC
    """),
        {"cliente": idCliente, "agencia": agencia},
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [CreditoCliente.model_validate(dict(fila)) for fila in filas]


@router.get("/{idCredito}/expediente", operation_id="CREExpedienteCredito")
def obtener_expediente(
    idCredito: IdCredito, conn: Db, usuario: UsuarioActual, response: Response
) -> ExpedienteCredito:
    credito = _credito(conn, idCredito, usuario)
    params = {"solicitud": credito["IdSolicitud"], "credito": idCredito}
    planes = conn.execute(
        text("""
        SELECT VersionPlan AS version, FechaPlan AS fecha,
               CAST(CASE WHEN VersionPlan=MAX(VersionPlan) OVER()
                              AND :anulado=0 THEN 1 ELSE 0 END AS bit) AS vigente
        FROM Credito.CreditoPlanDocumento WHERE IdSolicitud=:solicitud
        ORDER BY VersionPlan DESC
    """),
        {**params, "anulado": int(credito["Estado"] == "Anulado")},
    ).mappings()
    versiones = [PlanExpediente.model_validate(dict(fila)) for fila in planes]
    garantes = conn.execute(
        text("""
        SELECT g.IdGarante AS id_garante,
               CONCAT(g.Nombres, COALESCE(' '+g.Apellidos,'')) AS nombre,
               COALESCE(v.Estado,'Legado') AS estado
        FROM Credito.CreditoSolicitud s
        JOIN Credito.Garante g ON g.IdGarante=s.IdGarante OR EXISTS(
            SELECT 1 FROM Credito.CreditoGarante x
            WHERE x.IdSolicitud=s.IdSolicitud AND x.IdGarante=g.IdGarante
        )
        LEFT JOIN Credito.CreditoGarante v ON v.IdSolicitud=s.IdSolicitud AND v.IdGarante=g.IdGarante
        WHERE s.IdSolicitud=:solicitud
        ORDER BY g.IdGarante
    """),
        params,
    ).mappings()
    personas = [GaranteExpediente.model_validate(dict(fila)) for fila in garantes]
    retencion = (
        conn.execute(
            text("""
        SELECT r.Monto AS monto,r.Estado AS estado,r.FechaInicio AS fecha_inicio,r.FechaFin AS fecha_fin
        FROM Credito.Credito c JOIN Cuentas.Retencion r
          ON r.IdRetencion=c.IdRetencionGarantia AND r.IdCuenta=c.IdCuentaDesembolso
        WHERE c.IdCredito=:credito
    """),
            params,
        )
        .mappings()
        .one_or_none()
    )
    firmas = conn.execute(
        text("""
        SELECT Tipo AS tipo,VersionPlan AS version,
               CASE WHEN ClaveDocumento IS NULL THEN 'FISICO' ELSE 'PDF' END AS soporte
        FROM Credito.CreditoFirmaSolicitud WHERE IdSolicitud=:solicitud
        ORDER BY VersionPlan DESC,Tipo
    """),
        params,
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
    return ExpedienteCredito(
        planes=versiones,
        garantes=personas,
        retencion=RetencionExpediente.model_validate(dict(retencion))
        if retencion
        else None,
        firmas=[FirmaExpediente.model_validate(dict(fila)) for fila in firmas],
    )


@router.get("/{idCredito}/planes/{version}", operation_id="CREPlanCredito")
def obtener_pdf_plan(
    idCredito: IdCredito,
    version: Annotated[int, Path(gt=0, le=32767)],
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    with (
        auditar(
            "CRE_PLAN_DESCARGADO",
            "Credito.Credito",
            usuario,
            ip_cliente(request.scope),
            "Descarga de plan por crédito",
            str(idCredito),
        ) as evento,
        conn.begin(),
    ):
        credito = _credito(conn, idCredito, usuario)
        fila = (
            conn.execute(
                text("""
            SELECT ClaveDocumento,HashSha256 FROM Credito.CreditoPlanDocumento
            WHERE IdSolicitud=:solicitud AND VersionPlan=:version
        """),
                {"solicitud": credito["IdSolicitud"], "version": version},
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(404, "PLAN_NO_ENCONTRADO", "El plan no existe.")
        try:
            pdf = plan_pdf.leer_plan_pdf(
                obtener_servicio(), fila["ClaveDocumento"], bytes(fila["HashSha256"])
            )
        except ErrorDocumento as exc:
            raise problema(
                503, "PLAN_NO_DISPONIBLE", "No se pudo verificar el plan."
            ) from exc
        evento.confirmar(conn, cambios={"version": version})
    return respuesta_pdf(pdf.contenido, f"plan-credito-{idCredito}-v{version}.pdf")


def _credito(conn: Connection, id_credito: int, usuario: UsuarioActual):
    fila = (
        conn.execute(
            text("""
                SELECT IdCredito,NumeroCredito,IdSolicitud,IdCliente,IdAgencia,
                       IdSubProducto,MontoOriginal,CapitalPendiente,TasaNominalAnual,
                       Estado,EstadoCartera,Condicion,FechaDesembolso,FechaCancelacion
                FROM Credito.Credito WITH (HOLDLOCK)
                WHERE IdCredito=:credito
            """),
            {"credito": id_credito},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
    try:
        exigir_agencia_autorizada(usuario, str(fila["IdAgencia"]).strip())
    except HTTPException as exc:
        if exc.status_code == 403:
            raise problema(
                404, "CREDITO_NO_ENCONTRADO", "El crédito no existe."
            ) from None
        raise
    return dict(fila)


@router.get(
    "/{idCredito}/seguimiento",
    response_model=SeguimientoCredito,
    operation_id="CRESeguimientoCredito",
    openapi_extra={"x-roles": ["AUDITOR", "CONTADOR", "ADMIN"]},
)
def obtener_seguimiento(
    idCredito: IdCredito,
    conn: Db,
    bitacora: Annotated[Connection, Depends(seguridad)],
    usuario: UsuarioActual,
    response: Response,
) -> SeguimientoCredito:
    credito = _credito(conn, idCredito, usuario)
    cuotas = (
        conn.execute(
            text("""
            SELECT IdCuota AS id_cuota,Numero AS numero,Vencimiento AS vencimiento,
                   CapitalOriginal AS capital,CapitalAbonado AS capital_abonado,
                   Interes AS interes,InteresPagado AS interes_pagado,
                   TotalSeguros AS seguros,SegurosPagados AS seguros_pagados,
                   TotalImpuestos AS impuestos,ImpuestosPagados AS impuestos_pagados,
                   Estado AS estado
            FROM Credito.CreditoCuota WITH (HOLDLOCK)
            WHERE IdCredito=:credito ORDER BY Numero
        """),
            {"credito": idCredito},
        )
        .mappings()
        .all()
    )
    pagos = (
        conn.execute(
            text("""
            SELECT p.IdTransaccion AS id_transaccion,p.FechaPago AS fecha_pago,
                   p.TotalPagado AS monto,
                   CASE WHEN r.IdCreditoCuotaPago IS NULL THEN 'APLICADO' ELSE 'REVERSADO' END AS estado
            FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=p.IdCuota
            LEFT JOIN Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
              ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
            WHERE q.IdCredito=:credito
            ORDER BY p.FechaPago,p.IdTransaccion
        """),
            {"credito": idCredito},
        )
        .mappings()
        .all()
    )
    historial = (
        conn.execute(
            text("""
            WITH Historial AS (
                SELECT TipoEvento AS tipo, FechaUTC, CONCAT('evento:',IdEvento) AS referencia,
                       UsuarioID AS usuario_id, CAST(NULL AS int) AS nivel,
                       CASE WHEN TipoEvento IN ('Desembolso','PagoCompleto','PagoCuota','PagoReversado')
                            THEN Detalle END AS motivo,
                       CAST(NULL AS varchar(20)) AS estado_anterior,
                       CAST(NULL AS varchar(20)) AS estado_nuevo
                FROM Credito.CreditoEvento WITH (HOLDLOCK)
                WHERE IdCredito=:credito
                UNION ALL
                SELECT Decision, FechaUTC, CONCAT('decision:',IdAprobacion),
                       UsuarioID, NivelJerarquia, Observacion, NULL, NULL
                FROM Credito.CreditoAprobacion WITH (HOLDLOCK)
                WHERE IdSolicitud=:solicitud
                UNION ALL
                SELECT 'CONFIRMACION_CONDICIONES', ConfirmadoUTC,
                       CONCAT('confirmacion:', LOWER(CONVERT(char(36),ReferenciaAceptacion))),
                       ConfirmadoPor, CAST(NULL AS int), NULL, NULL, NULL
                FROM Credito.CreditoCondicionesAprobacion WITH (HOLDLOCK)
                WHERE IdSolicitud=:solicitud AND ReferenciaAceptacion IS NOT NULL
                UNION ALL
                SELECT 'CAMBIO_ESTADO_SOLICITUD',
                       CONVERT(datetime2, FechaHora AT TIME ZONE 'SA Pacific Standard Time' AT TIME ZONE 'UTC'),
                       CONCAT('estado-solicitud:',IdSolicitudHis),
                       ModificadoPor, NULL, CodigoMotivo, EstadoAnterior, EstadoNuevo
                FROM Credito.CreditoSolicitudHistorialEstado WITH (HOLDLOCK)
                WHERE IdSolicitud=:solicitud AND EstadoAnterior<>EstadoNuevo
            )
            SELECT tipo,CONVERT(varchar(33),FechaUTC,126)+'Z' AS fecha_utc,
                   referencia,usuario_id,nivel,motivo,estado_anterior,estado_nuevo
            FROM Historial ORDER BY FechaUTC,referencia
        """),
            {"credito": idCredito, "solicitud": credito["IdSolicitud"]},
        )
        .mappings()
        .all()
    )
    evidencia = auditoria_decisiones(bitacora, credito["IdSolicitud"])
    response.headers["Cache-Control"] = "no-store"
    return SeguimientoCredito(
        id_credito=credito["IdCredito"],
        numero_credito=credito["NumeroCredito"],
        id_solicitud=credito["IdSolicitud"],
        id_cliente=credito["IdCliente"],
        id_agencia=str(credito["IdAgencia"]).strip(),
        id_subproducto=credito["IdSubProducto"],
        monto_original=credito["MontoOriginal"],
        capital_pendiente=credito["CapitalPendiente"],
        tasa_nominal_anual=credito["TasaNominalAnual"],
        estado=credito["Estado"],
        estado_cartera=credito["EstadoCartera"],
        condicion=credito["Condicion"],
        fecha_desembolso=credito["FechaDesembolso"],
        fecha_cancelacion=credito["FechaCancelacion"],
        cuotas=[CuotaSeguimiento.model_validate(dict(fila)) for fila in cuotas],
        pagos=[PagoSeguimiento.model_validate(dict(fila)) for fila in pagos],
        historial=[
            EventoSeguimiento.model_validate(
                {**fila, "auditoria": evidencia.get(fila["referencia"], [])}
            )
            for fila in historial
        ],
    )


@router.get("/{idCredito}/operaciones", operation_id="CREOperacionesCredito")
def obtener_operaciones(
    idCredito: IdCredito,
    conn: Db,
    bitacora: Annotated[Connection, Depends(seguridad)],
    usuario: UsuarioActual,
    response: Response,
) -> list[OperacionCredito]:
    _credito(conn, idCredito, usuario)
    response.headers["Cache-Control"] = "no-store"
    return operaciones_credito(conn, bitacora, idCredito)


@router.get(
    "/{idCredito}/liquidacion",
    response_model=LiquidacionFecha,
    operation_id="CRELiquidacionAFecha",
    openapi_extra={"x-roles": ["AUDITOR", "CONTADOR", "ADMIN"]},
)
def liquidacion_a_fecha(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    fecha_corte: Annotated[date, Query(alias="fechaCorte")],
) -> LiquidacionFecha:
    credito = _credito(conn, idCredito, usuario)
    if fecha_corte < credito["FechaDesembolso"] or credito["Estado"] == "Anulado":
        raise problema(
            409,
            "CREDITO_NO_LIQUIDABLE",
            "El crédito no admite liquidación para esta consulta.",
        )
    fila = (
        conn.execute(
            text("""
            WITH PagosValidos AS (
                SELECT p.IdCuota,p.IdCreditoCuotaPago,p.Capital,p.Interes,
                       p.TotalSeguros,p.TotalImpuestos,p.RecargoMora,p.IdMora
                FROM Credito.CreditoCuotaPago p
                LEFT JOIN Credito.CreditoCuotaPagoReverso r
                  ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                 AND r.FechaReverso<=:corte
                WHERE p.FechaPago<=:corte AND r.IdCreditoCuotaPago IS NULL
            ),
            PagosMora AS (
                SELECT pm.IdMora,SUM(pm.MontoMora) AS Monto
                FROM Credito.CreditoCuotaPagoMora pm
                JOIN PagosValidos p ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                GROUP BY pm.IdMora
            ),
            MoraLegacy AS (
                SELECT p.IdMora,SUM(p.RecargoMora) AS Monto
                FROM PagosValidos p WHERE p.IdMora IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM Credito.CreditoCuotaPagoMora pm
                    WHERE pm.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                  )
                GROUP BY p.IdMora
            ),
            Mora AS (
                SELECT SUM(CASE WHEN m.RecargoMora-COALESCE(pm.Monto,0)-COALESCE(ml.Monto,0)>0
                                THEN m.RecargoMora-COALESCE(pm.Monto,0)-COALESCE(ml.Monto,0) ELSE 0 END) AS Pendiente
                FROM Credito.CreditoCuotaMora m
                JOIN Credito.CreditoCuota q ON q.IdCuota=m.IdCuota
                LEFT JOIN PagosMora pm ON pm.IdMora=m.IdMora
                LEFT JOIN MoraLegacy ml ON ml.IdMora=m.IdMora
                WHERE q.IdCredito=:credito AND m.FechaCalculo<=:corte
            ),
            Periodos AS (
                SELECT q.*, LAG(q.Vencimiento,1,:inicio) OVER(ORDER BY q.Numero,q.IdCuota) AS Inicio
                FROM Credito.CreditoCuota q WHERE q.IdCredito=:credito
            ),
            Resumen AS (
                SELECT
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.CapitalOriginal-COALESCE(p.Capital,0) ELSE 0 END) AS PrincipalVencido,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.Interes-COALESCE(p.Interes,0) ELSE 0 END) AS InteresVencido,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.TotalSeguros-COALESCE(p.Seguros,0) ELSE 0 END) AS SegurosVencidos,
                    SUM(CASE WHEN q.Vencimiento<=:corte THEN q.TotalImpuestos-COALESCE(p.Impuestos,0) ELSE 0 END) AS ImpuestosVencidos,
                    SUM(q.CapitalOriginal)-COALESCE(SUM(p.Capital),0) AS CapitalPendiente
                FROM Periodos q
                OUTER APPLY (
                    SELECT SUM(v.Capital) Capital,SUM(v.Interes) Interes,
                           SUM(v.TotalSeguros) Seguros,SUM(v.TotalImpuestos) Impuestos
                    FROM PagosValidos v WHERE v.IdCuota=q.IdCuota
                ) p
                WHERE q.IdCredito=:credito
            )
            SELECT COALESCE(r.CapitalPendiente,0) AS CapitalPendiente,
                   COALESCE(r.PrincipalVencido,0) AS PrincipalVencido,
                   COALESCE(r.InteresVencido,0) AS InteresVencido,
                   COALESCE(r.SegurosVencidos,0) AS SegurosVencidos,
                   COALESCE(r.ImpuestosVencidos,0) AS ImpuestosVencidos,
                   COALESCE(m.Pendiente,0) AS MoraPendiente,
                   periodo.Inicio AS InicioPeriodo,
                   periodo.Vencimiento AS FinPeriodo,
                   periodo.Interes AS InteresPeriodo,
                   periodo.Pagado AS InteresPagadoPeriodo
            FROM Resumen r CROSS JOIN Mora m
            OUTER APPLY (
                SELECT TOP(1) q.Inicio,q.Vencimiento,q.Interes,
                       COALESCE((SELECT SUM(v.Interes) FROM PagosValidos v
                                 WHERE v.IdCuota=q.IdCuota),0) AS Pagado
                FROM Periodos q WHERE q.Vencimiento>:corte
                ORDER BY q.Numero,q.IdCuota
            ) periodo
        """),
            {
                "corte": fecha_corte,
                "credito": idCredito,
                "inicio": credito["FechaDesembolso"],
            },
        )
        .mappings()
        .one()
    )
    valores = {
        k: Decimal(str(v or 0))
        for k, v in fila.items()
        if k not in {"InicioPeriodo", "FinPeriodo"}
    }
    if any(valor < 0 for valor in valores.values()):
        raise problema(
            409,
            "SALDO_CREDITO_INCONSISTENTE",
            "La historia de pagos supera el saldo contractual; solicite conciliación.",
        )
    total = sum(
        (
            valores[k]
            for k in (
                "PrincipalVencido",
                "InteresVencido",
                "SegurosVencidos",
                "ImpuestosVencidos",
                "MoraPendiente",
            )
        ),
        Decimal(0),
    )
    interes_no_vencido = Decimal(0)
    if fila.get("FinPeriodo") is not None:
        try:
            interes_no_vencido = max(
                Decimal(0),
                interes_del_periodo(
                    fila["InicioPeriodo"],
                    fila["FinPeriodo"],
                    fecha_corte,
                    valores["InteresPeriodo"],
                )
                - valores["InteresPagadoPeriodo"],
            )
        except ValueError:
            raise problema(
                409, "PLAN_CREDITO_INCONSISTENTE", "El período del plan no es válido."
            ) from None
    cancelacion = (
        total
        - valores["PrincipalVencido"]
        + valores["CapitalPendiente"]
        + interes_no_vencido
    )
    response.headers["Cache-Control"] = "no-store"
    return LiquidacionFecha(
        id_credito=idCredito,
        fecha_corte=fecha_corte,
        capital_pendiente=valores["CapitalPendiente"],
        principal_vencido=valores["PrincipalVencido"],
        interes_vencido=valores["InteresVencido"],
        seguros_vencidos=valores["SegurosVencidos"],
        impuestos_vencidos=valores["ImpuestosVencidos"],
        mora_pendiente=valores["MoraPendiente"],
        total_exigible_vencido=total,
        interes_ordinario_no_vencido=interes_no_vencido,
        total_cancelacion=cancelacion,
    )


@router.get(
    "/{idCredito}/mora",
    response_model=list[PeriodoMora],
    operation_id="CREMoraCredito",
    openapi_extra={"x-roles": ["AUDITOR", "CONTADOR", "ADMIN"]},
)
def obtener_mora(
    idCredito: IdCredito,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> list[PeriodoMora]:
    _credito(conn, idCredito, usuario)
    filas = (
        conn.execute(
            text("""
            SELECT m.IdMora AS id_mora,
                   q.Numero AS numero_cuota,
                   m.FechaCalculo AS fecha_calculo,
                   m.CapitalVencido AS capital_vencido,
                   m.TasaMoraAnual AS tasa_mora_anual,
                   m.DiasMora AS dias_mora,
                   m.RecargoMora AS recargo_mora,
                   CASE WHEN m.Liquidada=1 THEN 'LIQUIDADA' ELSE 'PENDIENTE' END AS estado,
                   m.FechaInicioMora AS fecha_inicio_mora,
                   m.FechaFinMora AS fecha_fin_mora,
                   CASE WHEN m.FechaLiquidacion IS NULL THEN NULL
                        ELSE CONVERT(varchar(33),m.FechaLiquidacion,126)+'Z' END AS fecha_liquidacion
            FROM Credito.CreditoCuotaMora m WITH (HOLDLOCK)
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=m.IdCuota
            WHERE q.IdCredito=:credito
            ORDER BY q.Numero,m.FechaCalculo,m.IdMora
        """),
            {"credito": idCredito},
        )
        .mappings()
        .all()
    )
    response.headers["Cache-Control"] = "no-store"
    return [PeriodoMora.model_validate(dict(fila)) for fila in filas]
