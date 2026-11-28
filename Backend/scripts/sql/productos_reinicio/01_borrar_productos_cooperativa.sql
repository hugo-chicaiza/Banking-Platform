/* Reinicio del catálogo de productos (2026-11-29) · CooperativaDB.

   Borra TODOS los productos, subproductos (modelos comerciales), sus vínculos, los tipos de
   crédito y tasas, y los datos que dependen de ellos: cuentas, tarjetas, créditos, sus
   transacciones y los asientos contables de esas transacciones.

   NO borra: clientes, catálogos (comisiones, seguros, redes, BIN, canales, sistemas de
   amortización), plan de cuentas, clases contables, las cuentas contables asignadas por tipo
   (se reutilizan), cajas, jornadas ni bóveda. Los cuadres
   de caja y los saldos de gavetas de cajero de días pasados quedan sin el detalle de los
   depósitos y retiros borrados (solo datos de prueba).

   Requisitos:
   - Correr DESPUÉS de la migración 202611291000_productos_grupos.
   - Por defecto es un ENSAYO: muestra cuántas filas borraría y revierte. Para borrar de
     verdad cambie @confirmar a 1.
   - Luego correr 02_borrar_tarjetas_seguridad.sql en SeguridadDB (PIN y PAN cifrados). */
SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @confirmar bit = 0;   -- 1 = borra de verdad; 0 = ensayo con ROLLBACK

IF COL_LENGTH('ProductosFinancieros.Producto', 'IdGrupoProducto') IS NULL
    THROW 57530, 'Aplique primero la migración 202611291000_productos_grupos.', 1;

BEGIN TRANSACTION;

DECLARE @resumen TABLE (Orden int IDENTITY, Tabla sysname, Filas int);

/* Transacciones y asientos a borrar */
CREATE TABLE #T (IdTransaccion bigint PRIMARY KEY);
INSERT #T SELECT IdTransaccion FROM Transacciones.Transaccion
WHERE IdCuenta IS NOT NULL OR IdCuentaDestino IS NOT NULL OR IdTarjeta IS NOT NULL;
INSERT #T SELECT DISTINCT x.IdTransaccion FROM (
    SELECT IdTransaccion FROM Credito.CreditoCuotaPago
    UNION SELECT IdTransaccion FROM Credito.CreditoCuotaAbono
    UNION SELECT IdTransaccionDesembolso FROM Credito.CreditoDesembolso WHERE IdTransaccionDesembolso IS NOT NULL) x
WHERE NOT EXISTS (SELECT 1 FROM #T t WHERE t.IdTransaccion = x.IdTransaccion);

CREATE TABLE #A (IdAsientoContable bigint PRIMARY KEY);
INSERT #A SELECT DISTINCT a.IdAsientoContable FROM Contabilidad.AsientoContable a
WHERE a.IdTransaccion IN (SELECT IdTransaccion FROM #T)
   OR a.IdAsientoContable IN (SELECT m.IdAsientoContable FROM Contabilidad.MovimientosContables m
                              JOIN #T t ON t.IdTransaccion = m.IdTransaccion);
-- Las reversiones de esos asientos también se van
WHILE @@ROWCOUNT > 0
    INSERT #A SELECT a.IdAsientoContable FROM Contabilidad.AsientoContable a
    WHERE a.IdAsientoReversion IN (SELECT IdAsientoContable FROM #A)
      AND NOT EXISTS (SELECT 1 FROM #A x WHERE x.IdAsientoContable = a.IdAsientoContable);

IF EXISTS (SELECT 1 FROM Boveda.NovedadCajero WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A))
   OR EXISTS (SELECT 1 FROM E201.Reclasificacion WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A))
    THROW 57531, 'Un asiento de cuentas o créditos está ligado a una novedad de cajero o a una reclasificación: revisar a mano.', 1;

/* Los disparadores de inmutabilidad impiden borrar historia; se apagan solo dentro de esta
   transacción (si algo falla, el ROLLBACK los deja encendidos). */
DISABLE TRIGGER Contabilidad.trg_AsientoContable_PeriodoAC01 ON Contabilidad.AsientoContable;
DISABLE TRIGGER Contabilidad.trg_AsientoContable_Reglas ON Contabilidad.AsientoContable;
DISABLE TRIGGER Contabilidad.trg_MovimientosContables_Inmutable ON Contabilidad.MovimientosContables;
DISABLE TRIGGER Credito.trg_CreditoCuota_Reglas ON Credito.CreditoCuota;
DISABLE TRIGGER Cuentas.trg_CuentaEvento_Inmutable ON Cuentas.CuentaEvento;
DISABLE TRIGGER Cuentas.trg_MovimientoTransaccion_Inmutable ON Cuentas.MovimientoTransaccion;
DISABLE TRIGGER Canal.trg_CuposModHis_Inmutable ON Canal.CuposModHis;
DISABLE TRIGGER ProductosFinancieros.trg_E304_Regla_EnUso ON ProductosFinancieros.ReglaNumeracion;
DISABLE TRIGGER Tarjeta.trg_CambioPINATMAplicado_Validar ON Tarjeta.CambioPINATMAplicado;
DISABLE TRIGGER Tarjeta.trg_Tarjeta_Reglas ON Tarjeta.Tarjeta;
DISABLE TRIGGER Tarjeta.trg_TarjetaHis_Inmutable ON Tarjeta.TarjetaHis;

/* 1. Contabilidad de esas transacciones */
DELETE FROM Contabilidad.MovimientosContables
WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A) OR IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Contabilidad.MovimientosContables', @@ROWCOUNT;
UPDATE Caja.MovimientosCaja SET IdAsientoContable = NULL WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
UPDATE Caja.DotacionesCaja SET IdAsientoContable = NULL WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
UPDATE Boveda.MovimientoBoveda SET IdAsientoContable = NULL WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
UPDATE Boveda.NovedadCajero SET IdAsientoResolucion = NULL WHERE IdAsientoResolucion IN (SELECT IdAsientoContable FROM #A);
UPDATE Boveda.SolicitudMovimientoBoveda SET IdAsientoDespacho = NULL WHERE IdAsientoDespacho IN (SELECT IdAsientoContable FROM #A);
UPDATE Boveda.SolicitudMovimientoBoveda SET IdAsientoConfirmacion = NULL WHERE IdAsientoConfirmacion IN (SELECT IdAsientoContable FROM #A);
UPDATE Boveda.SolicitudMovimientoBoveda SET IdAsientoNovedad = NULL WHERE IdAsientoNovedad IN (SELECT IdAsientoContable FROM #A);
UPDATE E201.ReciboReal SET IdAsientoContable = NULL WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
UPDATE Cuentas.Retencion SET IdAsiento = NULL, IdAsientoLiberacion = NULL;
UPDATE Contabilidad.AsientoContable SET IdAsientoReversion = NULL WHERE IdAsientoReversion IN (SELECT IdAsientoContable FROM #A);
DELETE FROM Contabilidad.AsientoContable WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
INSERT @resumen SELECT 'Contabilidad.AsientoContable', @@ROWCOUNT;

/* 2. Créditos */
DELETE FROM Credito.CreditoCuotaPago;                  INSERT @resumen SELECT 'Credito.CreditoCuotaPago', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuotaAbono;                 INSERT @resumen SELECT 'Credito.CreditoCuotaAbono', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuotaMora;                  INSERT @resumen SELECT 'Credito.CreditoCuotaMora', @@ROWCOUNT;
DELETE FROM Credito.CreditoRefinanciacion;             INSERT @resumen SELECT 'Credito.CreditoRefinanciacion', @@ROWCOUNT;
DELETE FROM Credito.CreditoPlanDetalleRubro;           INSERT @resumen SELECT 'Credito.CreditoPlanDetalleRubro', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuota;                      INSERT @resumen SELECT 'Credito.CreditoCuota', @@ROWCOUNT;
DELETE FROM Credito.CreditoDesembolso;                 INSERT @resumen SELECT 'Credito.CreditoDesembolso', @@ROWCOUNT;
DELETE FROM Credito.CreditoPlanAmortizacion;           INSERT @resumen SELECT 'Credito.CreditoPlanAmortizacion', @@ROWCOUNT;
DELETE FROM Credito.CreditoResumen;                    INSERT @resumen SELECT 'Credito.CreditoResumen', @@ROWCOUNT;
DELETE FROM Credito.CreditoDocumento WHERE IdCredito IS NOT NULL; INSERT @resumen SELECT 'Credito.CreditoDocumento', @@ROWCOUNT;
DELETE FROM Credito.CreditoGarante;                    INSERT @resumen SELECT 'Credito.CreditoGarante', @@ROWCOUNT;
DELETE FROM Credito.CreditoSolicitudHistorialEstado;   INSERT @resumen SELECT 'Credito.CreditoSolicitudHistorialEstado', @@ROWCOUNT;
DELETE FROM Credito.CreditoSolicitud;                  INSERT @resumen SELECT 'Credito.CreditoSolicitud', @@ROWCOUNT;

/* 3. Lo que cuelga de las transacciones */
-- Retiros de cajero de esas cuentas (el saldo de las gavetas queda sin esos retiros)
DELETE FROM ATM.GavetaMovimiento WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'ATM.GavetaMovimiento', @@ROWCOUNT;
DELETE FROM Boveda.BilleteSerie WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Boveda.BilleteSerie', @@ROWCOUNT;
DELETE FROM Caja.MovimientosCaja WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Caja.MovimientosCaja', @@ROWCOUNT;
DELETE FROM Transacciones.TransaccionComision WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Transacciones.TransaccionComision', @@ROWCOUNT;
DELETE FROM Cuentas.MovimientoTransaccion;             INSERT @resumen SELECT 'Cuentas.MovimientoTransaccion', @@ROWCOUNT;

/* 4. Tarjetas */
DELETE FROM Tarjeta.CambioPINATMAplicado;              INSERT @resumen SELECT 'Tarjeta.CambioPINATMAplicado', @@ROWCOUNT;
DELETE FROM Tarjeta.SolicitudAprobacionPendiente;      INSERT @resumen SELECT 'Tarjeta.SolicitudAprobacionPendiente', @@ROWCOUNT;
DELETE FROM Tarjeta.EnviosTarjeta WHERE IdTarjeta IS NOT NULL; INSERT @resumen SELECT 'Tarjeta.EnviosTarjeta', @@ROWCOUNT;
DELETE FROM Tarjeta.TarjetaHis;                        INSERT @resumen SELECT 'Tarjeta.TarjetaHis', @@ROWCOUNT;
DELETE FROM Transacciones.Transaccion WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Transacciones.Transaccion', @@ROWCOUNT;
DELETE FROM Tarjeta.Tarjeta;                           INSERT @resumen SELECT 'Tarjeta.Tarjeta', @@ROWCOUNT;

/* 5. Cuentas */
DELETE h FROM Canal.CuposModHis h
JOIN Canal.CanalCupoClienteCustom c ON c.IdCanalCupo = h.IdCanalCupoCliente;
INSERT @resumen SELECT 'Canal.CuposModHis', @@ROWCOUNT;
DELETE FROM Canal.CanalCupoClienteCustom;              INSERT @resumen SELECT 'Canal.CanalCupoClienteCustom', @@ROWCOUNT;
DELETE FROM Cuentas.CuentaAutorizado;                  INSERT @resumen SELECT 'Cuentas.CuentaAutorizado', @@ROWCOUNT;
DELETE FROM Cuentas.CuentaEvento;                      INSERT @resumen SELECT 'Cuentas.CuentaEvento', @@ROWCOUNT;
DELETE FROM Cuentas.Retencion;                         INSERT @resumen SELECT 'Cuentas.Retencion', @@ROWCOUNT;
DELETE FROM Cuentas.Cuenta;                            INSERT @resumen SELECT 'Cuentas.Cuenta', @@ROWCOUNT;

/* 6. Configuración de productos */
-- Las asignaciones por tipo (sin producto ni modelo) no dependen de los productos: se conservan
DELETE FROM Contabilidad.CuentaProducto WHERE IdProducto IS NOT NULL OR IdSubProducto IS NOT NULL;
INSERT @resumen SELECT 'Contabilidad.CuentaProducto (de productos y modelos)', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoCanalCupo;    INSERT @resumen SELECT 'ProductosFinancieros.ProductoCanalCupo', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoComision;     INSERT @resumen SELECT 'ProductosFinancieros.ProductoComision', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoRestriccion;  INSERT @resumen SELECT 'ProductosFinancieros.ProductoRestriccion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoSeguro;       INSERT @resumen SELECT 'ProductosFinancieros.ProductoSeguro', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoSistemaAmortizacion; INSERT @resumen SELECT 'ProductosFinancieros.ProductoSistemaAmortizacion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoTasaInteres;  INSERT @resumen SELECT 'ProductosFinancieros.ProductoTasaInteres', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.SecuenciaCuenta;      INSERT @resumen SELECT 'ProductosFinancieros.SecuenciaCuenta', @@ROWCOUNT;
UPDATE ProductosFinancieros.ReglaNumeracion SET IdReglaSecuencia = NULL;
DELETE FROM ProductosFinancieros.ReglaNumeracion;      INSERT @resumen SELECT 'ProductosFinancieros.ReglaNumeracion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.SubProductoCondicion; INSERT @resumen SELECT 'ProductosFinancieros.SubProductoCondicion', @@ROWCOUNT;
DELETE FROM Transacciones.ExoneracionComision;         INSERT @resumen SELECT 'Transacciones.ExoneracionComision', @@ROWCOUNT;
UPDATE ProductosFinancieros.SubProducto SET IdSubProductoRequerido = NULL;
DELETE FROM ProductosFinancieros.SubProducto;          INSERT @resumen SELECT 'ProductosFinancieros.SubProducto', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.Producto;             INSERT @resumen SELECT 'ProductosFinancieros.Producto', @@ROWCOUNT;

/* 7. Tipos de crédito y tasas (se crean de nuevo con cada subproducto de crédito) */
DELETE FROM Credito.TasaInteres;                       INSERT @resumen SELECT 'Credito.TasaInteres', @@ROWCOUNT;
DELETE FROM Credito.TipoCreditoImpuesto;               INSERT @resumen SELECT 'Credito.TipoCreditoImpuesto', @@ROWCOUNT;
DELETE FROM Credito.TipoCreditoSeguro;                 INSERT @resumen SELECT 'Credito.TipoCreditoSeguro', @@ROWCOUNT;
DELETE FROM Credito.TipoCredito;                       INSERT @resumen SELECT 'Credito.TipoCredito', @@ROWCOUNT;

ENABLE TRIGGER Contabilidad.trg_AsientoContable_PeriodoAC01 ON Contabilidad.AsientoContable;
ENABLE TRIGGER Contabilidad.trg_AsientoContable_Reglas ON Contabilidad.AsientoContable;
ENABLE TRIGGER Contabilidad.trg_MovimientosContables_Inmutable ON Contabilidad.MovimientosContables;
ENABLE TRIGGER Credito.trg_CreditoCuota_Reglas ON Credito.CreditoCuota;
ENABLE TRIGGER Cuentas.trg_CuentaEvento_Inmutable ON Cuentas.CuentaEvento;
ENABLE TRIGGER Cuentas.trg_MovimientoTransaccion_Inmutable ON Cuentas.MovimientoTransaccion;
ENABLE TRIGGER Canal.trg_CuposModHis_Inmutable ON Canal.CuposModHis;
ENABLE TRIGGER ProductosFinancieros.trg_E304_Regla_EnUso ON ProductosFinancieros.ReglaNumeracion;
ENABLE TRIGGER Tarjeta.trg_CambioPINATMAplicado_Validar ON Tarjeta.CambioPINATMAplicado;
ENABLE TRIGGER Tarjeta.trg_Tarjeta_Reglas ON Tarjeta.Tarjeta;
ENABLE TRIGGER Tarjeta.trg_TarjetaHis_Inmutable ON Tarjeta.TarjetaHis;

-- Ya sin productos, todos los grupos quedan listos para cargar desde cero
IF EXISTS (SELECT 1 FROM ProductosFinancieros.Producto)
    THROW 57532, 'Quedaron productos sin borrar.', 1;

SELECT Tabla, Filas FROM @resumen ORDER BY Orden;

IF @confirmar = 1
BEGIN
    COMMIT TRANSACTION;
    PRINT 'Borrado confirmado.';
END
ELSE
BEGIN
    ROLLBACK TRANSACTION;
    PRINT 'Ensayo: no se borró nada (cambie @confirmar a 1 para borrar).';
END;

DROP TABLE IF EXISTS #T;
DROP TABLE IF EXISTS #A;
