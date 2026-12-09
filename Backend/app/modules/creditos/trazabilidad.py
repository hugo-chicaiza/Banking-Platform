"""Vinculos de seguimiento basados en referencias del nucleo monetario."""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import field_serializer
from sqlalchemy import Connection, text

from app.core.api.schemas import CamelModel


class EvidenciaOperacion(CamelModel):
    id_evento: UUID
    trace_id: str | None
    usuario_id: int | None
    id_agencia: str | None
    roles_work_os: str | None
    fecha_utc: datetime
    motivo: str | None
    nivel: int | None = None
    principal: Decimal | None = None
    solca: Decimal | None = None


class OperacionCredito(CamelModel):
    id_transaccion: int
    id_transaccion_original: int | None
    tipo: Literal[
        "DESEMBOLSO",
        "PAGO",
        "ABONO",
        "CANCELACION",
        "REVERSO_DESEMBOLSO",
        "REVERSO_PAGO",
        "REVERSO_ABONO",
        "REVERSO_CANCELACION",
    ]
    usuario_id: int
    id_agencia: str | None
    fecha_contable: date
    fecha_hora: datetime
    monto: Decimal
    auditoria: list[EvidenciaOperacion]

    @field_serializer("id_transaccion", "id_transaccion_original", when_used="json")
    def serializar_id(self, valor: int | None) -> str | None:
        return str(valor) if valor is not None else None


_OPERACIONES = text("""
WITH Originales AS (
    SELECT IdTransaccionDesembolso AS id, 'DESEMBOLSO' AS tipo, 'TRX_OPERACION' AS codigo
    FROM Credito.CreditoDesembolso WHERE IdCredito=:credito
    UNION
    SELECT p.IdTransaccion,
           CASE WHEN ab.IdTransaccion IS NOT NULL THEN 'ABONO'
                WHEN p.EsCancelacionAnticipada=1 THEN 'CANCELACION' ELSE 'PAGO' END,
           CASE WHEN ab.IdTransaccion IS NOT NULL THEN 'CRE_ABONO_CAPITAL'
                WHEN p.EsCancelacionAnticipada=1 THEN 'CRE_CANCELACION_TOTAL' ELSE 'CRE_PAGO' END
    FROM Credito.CreditoCuotaPago p
    JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
    LEFT JOIN Credito.CreditoAbonoPlan ab ON ab.IdTransaccion=p.IdTransaccion AND ab.IdCredito=q.IdCredito
    WHERE q.IdCredito=:credito
),
Referencias AS (
    SELECT id,tipo,codigo FROM Originales
    UNION ALL
    SELECT r.IdTransaccion, CONCAT('REVERSO_',o.tipo), 'REVERSAR_TRANSACCION'
    FROM Originales o
    JOIN Transacciones.Transaccion r ON r.IdTransaccionRelacionada=o.id
    WHERE r.TipoOperacion='Reverso' AND r.CodigoRespuesta='00'
)
SELECT t.IdTransaccion AS id_transaccion,
       t.IdTransaccionRelacionada AS id_transaccion_original,
       t.CreadoPor AS usuario_id, t.IdAgencia AS id_agencia, t.Monto AS monto,
       CAST(t.FechaHoraSistema AT TIME ZONE 'SA Pacific Standard Time'
            AS datetimeoffset) AS fecha_hora,
       f.Fecha AS fecha_contable, r.tipo, r.codigo
FROM Referencias r
JOIN Transacciones.Transaccion t ON t.IdTransaccion=r.id
JOIN Contabilidad.FechaContable f ON f.IdFechaContable=t.IdFechaContable
ORDER BY t.IdTransaccion
""")

_BITACORA = text("""
SELECT r.id, a.IdEvento AS id_evento, a.IdCorrelacion AS trace_id,
       a.UsuarioID AS usuario_id, a.IdAgencia AS id_agencia,
       a.RolesWorkOS AS roles_work_os,
       a.FechaHoraUTC AT TIME ZONE 'UTC' AS fecha_utc,
       TRY_CONVERT(int,JSON_VALUE(a.Cambios,'$.nivelJerarquia')) AS nivel,
       TRY_CONVERT(decimal(18,2),JSON_VALUE(a.Cambios,'$.principal')) AS principal,
       TRY_CONVERT(decimal(18,2),JSON_VALUE(a.Cambios,'$.solca')) AS solca,
       CASE WHEN r.codigo='REVERSAR_TRANSACCION' AND
                 m.inicio>0
            THEN SUBSTRING(d.descripcion,m.inicio+DATALENGTH(r.prefijo),200)
            ELSE JSON_VALUE(a.Cambios,'$.motivoOperacion') END AS motivo
FROM OPENJSON(CAST(:referencias AS nvarchar(max)))
WITH (id varchar(100),codigo varchar(100),prefijo varchar(100)) r
JOIN Auditoria.vw_Bitacora a ON a.IdObjetivo=r.id AND a.CodigoEvento=r.codigo
LEFT JOIN Auditoria.vw_EventoDetalle e ON e.IdEvento=a.IdEvento
OUTER APPLY (SELECT JSON_VALUE(e.Contenido,'$.descripcion') AS descripcion) d
OUTER APPLY (SELECT CHARINDEX(' '+r.prefijo,' '+d.descripcion) AS inicio) m
WHERE a.TipoObjetivo='Transacciones.Transaccion' AND a.Resultado='Exitoso'
  AND a.IdEvento IS NOT NULL AND a.FechaHoraUTC IS NOT NULL
ORDER BY a.FechaHoraUTC,a.IdEvento
""")


def operaciones_credito(
    cooperativa: Connection, seguridad: Connection, id_credito: int
) -> list[OperacionCredito]:
    operaciones = cooperativa.execute(_OPERACIONES, {"credito": id_credito}).mappings()
    filas = [dict(fila) for fila in operaciones]
    if not filas:
        return []
    referencias = [
        {
            "id": str(fila["id_transaccion"]),
            "codigo": fila.pop("codigo"),
            "prefijo": f"transaccion={fila['id_transaccion_original']} motivo=",
        }
        for fila in filas
    ]
    evidencias: dict[int, list[EvidenciaOperacion]] = {}
    eventos = seguridad.execute(
        _BITACORA, {"referencias": json.dumps(referencias)}
    ).mappings()
    for evento in eventos:
        evidencias.setdefault(int(evento["id"]), []).append(
            EvidenciaOperacion.model_validate(dict(evento))
        )
    return [
        OperacionCredito.model_validate(
            {**fila, "auditoria": evidencias.get(fila["id_transaccion"], [])}
        )
        for fila in filas
    ]


def auditoria_decisiones(
    seguridad: Connection, id_solicitud: int
) -> dict[str, list[EvidenciaOperacion]]:
    filas = seguridad.execute(
        text("""
            SELECT CONCAT(r.tipo, ':', r.id) AS referencia,
                   a.IdEvento AS id_evento, a.IdCorrelacion AS trace_id,
                   a.UsuarioID AS usuario_id, a.IdAgencia AS id_agencia,
                   a.RolesWorkOS AS roles_work_os,
                   a.FechaHoraUTC AT TIME ZONE 'UTC' AS fecha_utc,
                   CAST(NULL AS varchar(200)) AS motivo,
                   TRY_CONVERT(int,COALESCE(JSON_VALUE(a.Cambios,'$.nivelJerarquia'),JSON_VALUE(a.Cambios,'$.nivel'))) AS nivel,
                   TRY_CONVERT(decimal(18,2),COALESCE(JSON_VALUE(a.Cambios,'$.principal'),JSON_VALUE(a.Cambios,'$.monto'))) AS principal
            FROM Auditoria.vw_Bitacora a
            CROSS APPLY (VALUES
                ('decision', JSON_VALUE(a.Cambios,'$.idAprobacion')),
                ('confirmacion', LOWER(JSON_VALUE(a.Cambios,'$.referenciaAceptacion'))),
                ('estado-solicitud', JSON_VALUE(a.Cambios,'$.idHistorial'))
            ) r(tipo,id)
            WHERE a.TipoObjetivo='Credito.CreditoSolicitud' AND a.IdObjetivo=:solicitud
              AND a.CodigoEvento IN ('CRE_DECISION','CRE_SOLICITUD_EVALUADA') AND a.Resultado='Exitoso'
              AND a.IdEvento IS NOT NULL AND a.FechaHoraUTC IS NOT NULL
              AND r.id IS NOT NULL
            ORDER BY a.FechaHoraUTC,a.IdEvento
        """),
        {"solicitud": str(id_solicitud)},
    ).mappings()
    por_referencia: dict[str, list[EvidenciaOperacion]] = {}
    for fila in filas:
        por_referencia.setdefault(fila["referencia"], []).append(
            EvidenciaOperacion.model_validate(dict(fila))
        )
    return por_referencia
