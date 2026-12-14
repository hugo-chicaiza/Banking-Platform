"""E7-12 · Evidencia contable interbancaria de la organización, agencia y corte."""

from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import Connection, text

from app.modules.caja.schemas import PuntoFinDeDia
from app.modules.interbancarias import auxiliar, conciliacion_transito

_SALIENTES = text("""
    SELECT c.Cantidad,c.TotalOrdenes AS Principal,c.Diferencia,c.IdCuentaContable,
           CASE
             WHEN cfg.IdCuentaContable IS NULL OR ca.EsImputable<>1 OR ca.Estado<>1 OR ca.EsCuentaValuacion<>0
                THEN 'NoCertificable'
             WHEN c.Diferencia<>0 THEN 'Diferencia'
             ELSE 'Cuadrada'
           END AS Resultado
    FROM Transacciones.InterbancariaConciliacion c
    LEFT JOIN Transacciones.InterbancariaAuxiliar cfg
      ON cfg.IdCuentaContable=c.IdCuentaContable AND cfg.IdOrganizacion=c.IdOrganizacion
        AND cfg.IdAgencia=c.IdAgencia AND cfg.VigenciaDesde<=:fecha
    LEFT JOIN Contabilidad.CuentasContables ca ON ca.IdCuentaContable=cfg.IdCuentaContable
    WHERE c.IdOrganizacion=:org AND c.IdAgencia=:agencia AND c.IdFechaContable=:dia
""")
_ENTRANTES = text("""
    SELECT c.Cantidad,c.Principal,c.Diferencia,c.IdCuentaContable,
           CASE WHEN c.Resultado='Cuadrada' AND (
               cfg.IdCuentaContable IS NULL OR a.EsImputable<>1 OR a.Estado<>1
               OR a.EsCuentaValuacion<>0 OR EXISTS (
                   SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=a.IdCuentaContable
               )
           ) THEN 'NoCertificable' ELSE c.Resultado END AS Resultado
    FROM Transacciones.InterbancariaTransitoConciliacion c
    LEFT JOIN Transacciones.InterbancariaTransitoAuxiliar cfg
      ON cfg.IdCuentaContable=c.IdCuentaContable AND cfg.IdOrganizacion=c.IdOrganizacion
        AND cfg.IdAgencia=c.IdAgencia AND cfg.VigenciaDesde<=:fecha
    LEFT JOIN Contabilidad.CuentasContables a ON a.IdCuentaContable=cfg.IdCuentaContable
    WHERE c.IdOrganizacion=:org AND c.IdAgencia=:agencia AND c.IdFechaContable=:dia
""")
_OBLIGACIONES = text("""
    SELECT e.Hito,COUNT_BIG(*) AS Cantidad,SUM(COALESCE(o.Principal,r.Monto)) AS Principal
    FROM Transacciones.InterbancariaEfecto e
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
    LEFT JOIN Transacciones.OrdenInterbancaria o ON o.IdOrden=e.IdOrden
    LEFT JOIN Transacciones.TransferenciaRecibida r ON r.IdRecibida=e.IdRecibida
    WHERE e.IdOrganizacion=:org AND e.IdAgencia=:agencia AND f.Fecha<=:fecha
      AND e.Hito IN ('I01','I05')
      AND NOT EXISTS (
          SELECT 1 FROM Transacciones.InterbancariaEfecto fin
          JOIN Contabilidad.FechaContable d ON d.IdFechaContable=fin.IdFechaContable
          WHERE d.Fecha<=:fecha AND
              ((fin.IdOrden=e.IdOrden AND fin.Etapa='Cierre')
                OR (fin.IdRecibida=e.IdRecibida AND fin.Etapa='Resolucion'))
      )
    GROUP BY e.Hito
""")


def _punto(codigo: str, nombre: str, evidencia, obligacion) -> PuntoFinDeDia:
    anterior = evidencia or obligacion or {"Cantidad": 0, "Principal": Decimal(0)}
    cantidad, monto = anterior["Cantidad"], anterior["Principal"]
    detalle = f"{cantidad} obligación(es) abiertas por {monto:.2f}."
    estado: Literal["OK", "FALLIDO", "NO_DISPONIBLE"]
    if evidencia is None:
        estado = "NO_DISPONIBLE"
        detalle += " El cierre todavía no tiene evidencia de conciliación."
    elif evidencia["Resultado"] == "NoCertificable":
        estado = "FALLIDO"
        detalle += " El auxiliar no puede certificarse. Revise la configuración o los movimientos ajenos."
    elif evidencia["Resultado"] == "Diferencia":
        estado = "FALLIDO"
        detalle += " El saldo del auxiliar difiere del principal esperado."
    else:
        estado = "OK"
        detalle += " Conciliación registrada para este corte."
    if evidencia is not None and evidencia["Diferencia"] is not None:
        detalle += f" Diferencia registrada: {evidencia['Diferencia']:.2f}."
    return PuntoFinDeDia(
        codigo=codigo,
        nombre=nombre,
        estado=estado,
        cantidad=cantidad,
        detalle=detalle,
        pendientes=[],
    )


def consultar(
    conn: Connection, org: str, agencia: str, id_dia: int, fecha: date, cerrado: bool
) -> list[PuntoFinDeDia]:
    datos = {"org": org, "agencia": agencia, "dia": id_dia, "fecha": fecha}
    disponible = (
        conn.execute(
            text("""
        SELECT OBJECT_ID(N'Transacciones.InterbancariaConciliacion',N'U') AS salida,
               OBJECT_ID(N'Transacciones.InterbancariaTransitoConciliacion',N'U') AS entrada
        """)
        )
        .mappings()
        .one()
    )
    if disponible["salida"] is None and disponible["entrada"] is None:
        return []
    obligaciones = {f["Hito"]: f for f in conn.execute(_OBLIGACIONES, datos).mappings()}
    puntos = []
    for direccion, codigo, nombre, consulta, ingreso, tiene_ajenos in (
        (
            "salida",
            "INTERBANCARIAS_CONCILIACION_SALIDA",
            "Conciliación de transferencias enviadas",
            _SALIENTES,
            "I01",
            auxiliar.tiene_movimientos_ajenos,
        ),
        (
            "entrada",
            "INTERBANCARIAS_CONCILIACION_TRANSITO",
            "Conciliación de transferencias en tránsito",
            _ENTRANTES,
            "I05",
            conciliacion_transito.tiene_movimientos_ajenos,
        ),
    ):
        if disponible[direccion] is not None:
            evidencia = (
                conn.execute(consulta, datos).mappings().one_or_none()
                if cerrado
                else None
            )
            if (
                evidencia is not None
                and evidencia["Resultado"] == "Cuadrada"
                and tiene_ajenos(
                    conn, org, agencia, fecha, evidencia["IdCuentaContable"]
                )
            ):
                evidencia = dict(evidencia) | {"Resultado": "NoCertificable"}
            puntos.append(_punto(codigo, nombre, evidencia, obligaciones.get(ingreso)))
    return puntos
