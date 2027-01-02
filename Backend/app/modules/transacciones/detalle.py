"""E7-12 · Detalle ampliado de una transacción (solo lectura).

El llamador ya comprobó el alcance. La respuesta omite saldos, y del documento de la
persona en ventanilla solo entrega los últimos cuatro caracteres.
"""

from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.transacciones.schemas import (
    AprobacionTransaccion,
    AsientoTransaccion,
    ComisionTransaccion,
    ImpresionesTransaccion,
    ImpuestoTransaccion,
    MovimientoCajaTransaccion,
    MovimientoCuentaTransaccion,
    PersonaTransaccion,
    ReversoTransaccion,
)

Fila = dict[str, Any]


def _filas(conn: Connection, sql: str, id_transaccion: int) -> list[Fila]:
    return [
        dict(fila)
        for fila in conn.execute(text(sql), {"id": id_transaccion}).mappings()
    ]


def _existe(conn: Connection, tabla: str) -> bool:
    return (
        conn.execute(
            text("SELECT OBJECT_ID(:tabla, N'U')"), {"tabla": tabla}
        ).scalar_one()
        is not None
    )


def _documento_enmascarado(numero: str | None) -> str | None:
    limpio = (numero or "").strip()
    if not limpio:
        return None
    return f"****{limpio[-4:]}" if len(limpio) > 4 else "****"


def _persona(conn: Connection, id_transaccion: int) -> PersonaTransaccion | None:
    filas = _filas(
        conn,
        """
        SELECT p.Rol, p.CodigoTipoDocumento, p.DocumentoVerificado,
               COALESCE(p.NumeroDocumento, cl.Identificacion) AS NumeroDocumento,
               COALESCE(p.Nombre, NULLIF(TRIM(cl.RazonSocial), ''),
                   NULLIF(TRIM(CONCAT_WS(' ', cl.Nombres, cl.Apellidos)), '')) AS Nombre,
               CASE WHEN p.DeclaraOrigenFondos IS NULL THEN 0 ELSE 1 END AS DeclaraOrigen
        FROM Transacciones.TransaccionPersona AS p
        LEFT JOIN Clientes.Cliente AS cl ON cl.IdCliente = p.IdCliente
        WHERE p.IdTransaccion = :id
        """,
        id_transaccion,
    )
    if not filas:
        return None
    fila = filas[0]
    return PersonaTransaccion(
        rol=fila["Rol"],
        nombre=fila["Nombre"],
        tipo_documento=fila["CodigoTipoDocumento"],
        documento_enmascarado=_documento_enmascarado(fila["NumeroDocumento"]),
        documento_verificado=bool(fila["DocumentoVerificado"]),
        declara_origen_fondos=bool(fila["DeclaraOrigen"]),
    )


def _impresiones(
    conn: Connection, id_transaccion: int
) -> ImpresionesTransaccion | None:
    """None si la base todavía no tiene la tabla de E7-07."""
    if not _existe(conn, "Transacciones.ComprobanteImpresion"):
        return None
    total = conn.execute(
        text(
            "SELECT COUNT(*) FROM Transacciones.ComprobanteImpresion"
            " WHERE IdTransaccion = :id"
        ),
        {"id": id_transaccion},
    ).scalar_one()
    return ImpresionesTransaccion(total=total, reimpresiones=max(total - 1, 0))


def _impuestos(conn: Connection, id_transaccion: int) -> dict[int, ImpuestoTransaccion]:
    """Impuesto por comisión; vacío si la base todavía no tiene la migración de E7-05."""
    if not _existe(conn, "Transacciones.ComisionImpuesto"):
        return {}
    return {
        f["IdComision"]: ImpuestoTransaccion(
            tratamiento=f["Tratamiento"],
            base_imponible=f["BaseImponible"],
            porcentaje=f["PorcentajeImpuesto"],
            monto=f["MontoImpuesto"],
        )
        for f in _filas(
            conn,
            """
            SELECT tc.IdComision, i.Tratamiento, tc.BaseImponible, tc.PorcentajeImpuesto,
                   tc.MontoImpuesto
            FROM Transacciones.TransaccionComision AS tc
            JOIN Transacciones.ComisionImpuesto AS i
              ON i.IdComisionImpuesto = tc.IdComisionImpuesto
            WHERE tc.IdTransaccion = :id
            """,
            id_transaccion,
        )
    }


def _aprobacion(
    id_solicitud: int | None, organizacion: str | None
) -> AprobacionTransaccion | None:
    """La solicitud vive en SeguridadDB: solo se abre esa conexión si existe."""
    if id_solicitud is None:
        return None
    if organizacion is None:
        return AprobacionTransaccion(id_solicitud=id_solicitud)
    from app.modules.aprobaciones.router import servicio

    with servicio().seguridad.connect() as seg:
        fila = (
            seg.execute(
                text("""
                SELECT Estado, NombreSolicitante, NombreResolutor
                FROM Seguridad.SolicitudAprobacion
                WHERE IdSolicitud = :id AND IdOrganizacion = :org
                """),
                {"id": id_solicitud, "org": organizacion},
            )
            .mappings()
            .first()
        )
    if fila is None:
        return AprobacionTransaccion(id_solicitud=id_solicitud)
    return AprobacionTransaccion(
        id_solicitud=id_solicitud,
        estado=fila["Estado"],
        solicitante=fila["NombreSolicitante"],
        aprobador=fila["NombreResolutor"],
    )


def _reverso(conn: Connection, id_transaccion: int) -> ReversoTransaccion | None:
    filas = _filas(
        conn,
        """
        SELECT t.IdTransaccion, t.NumeroComprobante, t.Estado, t.FechaHoraSistema,
               t.MotivoReverso, v.FechaValor
        FROM Transacciones.Transaccion t
        LEFT JOIN Transacciones.ReversoFechaValor v
          ON v.IdEntidad = t.IdEntidad AND v.IdTransaccion = t.IdTransaccion
        WHERE t.IdTransaccionRelacionada = :id AND t.TipoOperacion = 'Reverso'
        """,
        id_transaccion,
    )
    if not filas:
        return None
    fila = filas[0]
    return ReversoTransaccion(
        id_transaccion=fila["IdTransaccion"],
        numero_comprobante=fila["NumeroComprobante"],
        estado=fila["Estado"],
        fecha_hora_sistema=fila["FechaHoraSistema"],
        motivo=fila["MotivoReverso"],
        fecha_valor=fila["FechaValor"],
    )


def consultar(
    conn: Connection, id_transaccion: int, organizacion: str | None
) -> dict[str, Any]:
    """Campos que `TransaccionDetalle` agrega a `Transaccion`."""
    propias = _filas(
        conn,
        """
        SELECT t.IdSolicitud, t.MotivoReverso, v.FechaValor
        FROM Transacciones.Transaccion t
        LEFT JOIN Transacciones.ReversoFechaValor v
          ON v.IdEntidad = t.IdEntidad AND v.IdTransaccion = t.IdTransaccion
        WHERE t.IdTransaccion = :id
        """,
        id_transaccion,
    )
    if not propias:
        raise problema(404, "TRANSACCION_NO_ENCONTRADA", "La transacción no existe.")
    impuestos = _impuestos(conn, id_transaccion)
    return {
        "motivo_reverso": propias[0]["MotivoReverso"],
        "fecha_valor": propias[0]["FechaValor"],
        "movimientos_cuenta": [
            MovimientoCuentaTransaccion(
                id_movimiento=f["IdMovimiento"],
                id_cuenta=f["IdCuenta"],
                tipo_movimiento=f["TipoMovimiento"],
                rol_cuenta=f["RolCuenta"],
                monto=f["Monto"],
            )
            for f in _filas(
                conn,
                """
                SELECT IdMovimiento, IdCuenta, TipoMovimiento, RolCuenta, Monto
                FROM Cuentas.MovimientoTransaccion
                WHERE IdTransaccion = :id ORDER BY IdMovimiento
                """,
                id_transaccion,
            )
        ],
        "movimientos_caja": [
            MovimientoCajaTransaccion(
                id_movimiento_caja=f["IdMovimientoCaja"],
                id_jornada_caja=f["IdJornadaCaja"],
                codigo_tipo_movimiento=f["Codigo"],
                naturaleza=f["Naturaleza"],
                monto=f["Monto"],
            )
            for f in _filas(
                conn,
                """
                SELECT mc.IdMovimientoCaja, mc.IdJornadaCaja, tm.Codigo, tm.Naturaleza,
                       mc.Monto
                FROM Caja.MovimientosCaja AS mc
                JOIN Caja.TipoMovimientoCaja AS tm
                  ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
                WHERE mc.IdTransaccion = :id ORDER BY mc.IdMovimientoCaja
                """,
                id_transaccion,
            )
        ],
        "comisiones": [
            ComisionTransaccion(
                id_comision=f["IdComision"],
                monto_aplicado=f["MontoAplicado"],
                impuesto=impuestos.get(f["IdComision"]),
                exonerada=bool(f["Exonerada"]),
                motivo_exoneracion=f["MotivoExoneracion"],
                id_transaccion_cobro=f["IdTransaccionCobro"],
            )
            for f in _filas(
                conn,
                """
                SELECT IdComision, MontoAplicado, Exonerada, MotivoExoneracion,
                       IdTransaccionCobro
                FROM Transacciones.TransaccionComision
                WHERE IdTransaccion = :id ORDER BY IdTransaccionComision
                """,
                id_transaccion,
            )
        ],
        "asientos": [
            AsientoTransaccion(
                id_asiento_contable=f["IdAsientoContable"],
                numero_asiento=f["NumeroAsiento"],
                fecha_asiento=f["FechaAsiento"],
                estado=f["Estado"],
                total=f["TotalDebito"],
            )
            for f in _filas(
                conn,
                # El asiento se enlaza por la transacción o por su movimiento de caja
                """
                SELECT a.IdAsientoContable, a.NumeroAsiento, a.FechaAsiento, a.Estado,
                       a.TotalDebito
                FROM Contabilidad.AsientoContable AS a
                WHERE a.IdAsientoContable IN (
                    SELECT IdAsientoContable FROM Contabilidad.AsientoContable
                    WHERE IdTransaccion = :id
                    UNION
                    SELECT IdAsientoContable FROM Caja.MovimientosCaja
                    WHERE IdTransaccion = :id AND IdAsientoContable IS NOT NULL
                )
                ORDER BY a.IdAsientoContable
                """,
                id_transaccion,
            )
        ],
        "persona": _persona(conn, id_transaccion),
        "reverso": _reverso(conn, id_transaccion),
        "impresiones": _impresiones(conn, id_transaccion),
        "aprobacion": _aprobacion(propias[0]["IdSolicitud"], organizacion),
    }
