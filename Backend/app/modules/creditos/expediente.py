"""Read the snapshots linked to a credit application within the reviewer's scope."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.db import get_engine
from app.modules.creditos import niveles
from app.modules.creditos.configuracion_schemas import Organo
from app.modules.parametros.service import hoy


class GaranteResumen(CamelModel):
    id_garante: int
    es_externo: bool
    ingreso_mensual: Decimal | None


class HistorialRevision(CamelModel):
    fecha_hora: datetime
    estado_nuevo: str | None
    codigo_motivo: str | None


class Expediente(CamelModel):
    monto: Decimal
    plazo_meses: int
    cuota_referencial: Decimal
    capacidad_evaluada: Decimal | None
    nivel_requerido: int
    aprobaciones_requeridas: int = 1
    ponderacion_requerida: int = 1
    organos_requeridos: list[Organo] = Field(default_factory=list)
    motivos: list[niveles.Motivo] = Field(default_factory=list)
    ingreso_mensual: Decimal | None
    gasto_mensual: Decimal | None
    cuota_deuda_externa: Decimal | None
    fecha_declaracion: datetime | None
    score: int | None
    dias_mora: int | None
    deuda_sistema: Decimal | None
    fecha_reporte: date | None
    garantes: list[GaranteResumen]
    historial: list[HistorialRevision]
    # Falso si la decisión se rechazaría a quien consulta
    puede_decidir: bool = False


_EXPEDIENTE = text("""
    SELECT s.Monto AS monto, s.PlazoMeses AS plazo_meses,
           s.CuotaReferencial AS cuota_referencial,
           CASE WHEN :ver=1 THEN s.CapacidadPago END AS capacidad_evaluada, r.Nivel AS nivel_requerido,
           CASE WHEN :ver=1 THEN f.IngresoMensual END AS ingreso_mensual, CASE WHEN :ver=1 THEN f.GastoMensual END AS gasto_mensual,
           CASE WHEN :ver=1 THEN f.CuotaDeudaExterna END AS cuota_deuda_externa, f.FechaDeclaracion AS fecha_declaracion,
           CASE WHEN :ver=1 THEN b.Score END AS score, CASE WHEN :ver=1 THEN b.DiasMoraMaxima END AS dias_mora, CASE WHEN :ver=1 THEN b.DeudaSistema END AS deuda_sistema,
           CASE WHEN :ver=1 THEN b.FechaReporte END AS fecha_reporte
    FROM Credito.CreditoSolicitud s WITH (HOLDLOCK)
    JOIN Clientes.Cliente c WITH (HOLDLOCK) ON c.IdCliente=s.IdCliente
    LEFT JOIN Credito.SituacionFinanciera f ON f.IdSituacion=s.IdSituacion AND f.IdCliente=s.IdCliente
    LEFT JOIN Credito.ReporteBuro b ON b.IdReporte=s.IdReporteBuro AND b.IdCliente=s.IdCliente
         AND s.ConsienteConsultaBuro=1 AND c.ConsentimientoDatos=1
         AND b.FechaConsentimiento=c.FechaConsentimiento
    CROSS APPLY (
        SELECT MAX(n.Nivel) AS Nivel
        FROM Credito.fn_ConfiguracionVigente('niveles', s.IdTipoCredito, :dia) cfg
        CROSS APPLY OPENJSON(cfg.Filas) WITH (
            Desde decimal(18,2) '$.montoDesde', Hasta decimal(18,2) '$.montoHasta',
            Nivel int '$.nivelJerarquiaMinimo'
        ) n
        WHERE (s.Monto>=n.Desde AND (n.Hasta IS NULL OR s.Monto<=n.Hasta))
           OR n.Nivel=(
             SELECT MAX(l.Nivel) FROM OPENJSON(cfg.Filas) WITH (
                Hasta decimal(18,2) '$.montoHasta', Nivel int '$.nivelJerarquiaMinimo'
             ) l
             HAVING COUNT(*)=COUNT(l.Hasta) AND s.Monto>MAX(l.Hasta)
           )
    ) r
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia AND s.Estado='REVISION_MANUAL'
      AND s.CreadoPor<>:actor AND r.Nivel BETWEEN 1 AND :nivel
      AND EXISTS (
          SELECT 1 FROM Clientes.Cliente deudor WHERE deudor.IdCliente=s.IdCliente
            AND NULLIF(LTRIM(RTRIM(deudor.Identificacion)), '') IS NOT NULL
            AND LTRIM(RTRIM(deudor.Identificacion))<>:documento
      )
      AND NOT EXISTS (
          SELECT 1
          FROM Credito.Garante g WITH (HOLDLOCK)
          LEFT JOIN Clientes.Cliente titular ON titular.IdCliente=g.IdCliente
          WHERE (g.IdGarante=s.IdGarante OR EXISTS (
              SELECT 1 FROM Credito.CreditoGarante v WITH (HOLDLOCK)
              WHERE v.IdSolicitud=s.IdSolicitud AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
          )) AND (:documento IN (LTRIM(RTRIM(g.Identificacion)), LTRIM(RTRIM(titular.Identificacion))))
      )
""")
_GARANTES = text("""
    SELECT g.IdGarante AS id_garante, g.EsExterno AS es_externo,
           CASE WHEN :ver=1 THEN g.IngresoMensual END AS ingreso_mensual
    FROM Credito.Garante g
    JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=:id
    WHERE g.IdGarante=s.IdGarante OR EXISTS (
        SELECT 1 FROM Credito.CreditoGarante v
        WHERE v.IdSolicitud=s.IdSolicitud AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
    )
    ORDER BY g.IdGarante
""")
_HISTORIAL = text("""
    SELECT TOP (25) FechaHora AS fecha_hora, EstadoNuevo AS estado_nuevo, CodigoMotivo AS codigo_motivo
    FROM Credito.CreditoSolicitudHistorialEstado
    WHERE IdSolicitud=:id
    ORDER BY FechaHora DESC, IdSolicitudHis DESC
""")


def documento_operador(actor: int) -> str:
    with get_engine("seguridad").connect() as seguridad:
        documento = seguridad.execute(
            text("""
                SELECT NULLIF(LTRIM(RTRIM(Cedula)), '') FROM Organizacion.Usuarios
                WHERE UsuarioID=:actor AND Estado='Activo'
            """),
            {"actor": actor},
        ).scalar_one_or_none()
    if not documento:
        raise problema(
            403, "OPERADOR_SIN_DATOS", "El operador requiere identidad registrada."
        )
    return str(documento)


def consultar(
    conn: Connection,
    solicitud: int,
    agencia: str,
    actor: int,
    nivel: int,
    *,
    ver_financiero: bool,
) -> Expediente:
    documento = documento_operador(actor)
    fila = (
        conn.execute(
            _EXPEDIENTE,
            {
                "id": solicitud,
                "agencia": agencia,
                "actor": actor,
                "nivel": nivel,
                "dia": hoy(),
                "documento": documento,
                "ver": int(ver_financiero),
            },
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(
            404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no esta disponible."
        )
    exigencia = niveles.exigir(conn, solicitud, fila["monto"], hoy(), agencia)
    parametros = {"id": solicitud}
    return Expediente.model_validate(
        {
            **fila,
            "nivel_requerido": exigencia.nivel,
            "aprobaciones_requeridas": exigencia.votos,
            "ponderacion_requerida": exigencia.ponderacion,
            "organos_requeridos": exigencia.organos,
            "motivos": exigencia.motivos,
            "garantes": conn.execute(
                _GARANTES, {**parametros, "ver": int(ver_financiero)}
            )
            .mappings()
            .all(),
            "historial": conn.execute(_HISTORIAL, parametros).mappings().all(),
        }
    )
