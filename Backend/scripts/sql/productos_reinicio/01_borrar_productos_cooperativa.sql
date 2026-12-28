/* Reinicio del catálogo de productos (2026-11-29) · CooperativaDB.

   Borra TODOS los productos, subproductos (modelos comerciales), sus vínculos, los tipos de
   crédito y tasas, y los datos que dependen de ellos: cuentas, tarjetas, créditos, sus
   transacciones y los asientos contables de esas transacciones.

   También borra del plan de cuentas las cuentas creadas para un producto o modelo borrado
   (su capital), solo si nada más las usa: sin movimientos, reclasificaciones, plantillas,
   comisiones, seguros ni subcuentas, y fuera del catálogo regulador. Las que se conservan
   salen en el resumen con el motivo.

   NO borra: clientes, catálogos (comisiones, seguros, redes, BIN, canales, sistemas de
   amortización), el resto del plan de cuentas, clases contables, las cuentas contables
   asignadas por tipo (se reutilizan), cajas, jornadas ni bóveda. Los cuadres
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

/* Lo que se borra: los productos y todo lo que cuelga de ellos. Cada DELETE y UPDATE de abajo
   se filtra por uno de estos conjuntos. */
CREATE TABLE #P (IdProducto int PRIMARY KEY);
INSERT #P SELECT IdProducto FROM ProductosFinancieros.Producto;
CREATE TABLE #SP (IdSubProducto int PRIMARY KEY);
INSERT #SP SELECT IdSubProducto FROM ProductosFinancieros.SubProducto WHERE IdProducto IN (SELECT IdProducto FROM #P);
CREATE TABLE #TC (IdTipoCredito int PRIMARY KEY);
INSERT #TC SELECT DISTINCT IdTipoCredito FROM ProductosFinancieros.Producto
WHERE IdTipoCredito IS NOT NULL AND IdProducto IN (SELECT IdProducto FROM #P);
CREATE TABLE #TA (IdTasaInteres int PRIMARY KEY);
INSERT #TA SELECT DISTINCT IdTasaInteres FROM ProductosFinancieros.ProductoTasaInteres
WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT #TA SELECT IdTasaInteres FROM Credito.TasaInteres
WHERE IdTipoCredito IN (SELECT IdTipoCredito FROM #TC) AND IdTasaInteres NOT IN (SELECT IdTasaInteres FROM #TA);
CREATE TABLE #C (IdCuenta bigint PRIMARY KEY);
INSERT #C SELECT IdCuenta FROM Cuentas.Cuenta WHERE IdProducto IN (SELECT IdProducto FROM #P);
CREATE TABLE #TJ (IdTarjeta bigint PRIMARY KEY);
INSERT #TJ SELECT IdTarjeta FROM Tarjeta.Tarjeta WHERE IdProducto IN (SELECT IdProducto FROM #P);
CREATE TABLE #S (IdSolicitud bigint PRIMARY KEY);
INSERT #S SELECT IdSolicitud FROM Credito.CreditoSolicitud WHERE IdProducto IN (SELECT IdProducto FROM #P);
CREATE TABLE #CU (IdCuota bigint PRIMARY KEY);
INSERT #CU SELECT IdCuota FROM Credito.CreditoCuota WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
CREATE TABLE #CC (IdCuentaContable int PRIMARY KEY);
INSERT #CC SELECT DISTINCT IdCuentaContable FROM Contabilidad.CuentaProducto
WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
CREATE TABLE #PL (IdPlanCuota bigint PRIMARY KEY);
INSERT #PL SELECT IdPlanCuota FROM Credito.CreditoPlanAmortizacion WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);

/* Transacciones y asientos a borrar */
CREATE TABLE #T (IdTransaccion bigint PRIMARY KEY);
INSERT #T SELECT IdTransaccion FROM Transacciones.Transaccion
WHERE IdCuenta IN (SELECT IdCuenta FROM #C) OR IdCuentaDestino IN (SELECT IdCuenta FROM #C)
   OR IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT #T SELECT DISTINCT x.IdTransaccion FROM (
    SELECT IdTransaccion FROM Credito.CreditoCuotaPago WHERE IdCuota IN (SELECT IdCuota FROM #CU)
    UNION SELECT IdTransaccion FROM Credito.CreditoCuotaAbono WHERE IdCuota IN (SELECT IdCuota FROM #CU)
    UNION SELECT IdTransaccionDesembolso FROM Credito.CreditoDesembolso
          WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S) AND IdTransaccionDesembolso IS NOT NULL) x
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
UPDATE Cuentas.Retencion SET IdAsiento = NULL, IdAsientoLiberacion = NULL WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
UPDATE Contabilidad.AsientoContable SET IdAsientoReversion = NULL WHERE IdAsientoReversion IN (SELECT IdAsientoContable FROM #A);
DELETE FROM Contabilidad.AsientoContable WHERE IdAsientoContable IN (SELECT IdAsientoContable FROM #A);
INSERT @resumen SELECT 'Contabilidad.AsientoContable', @@ROWCOUNT;

/* 2. Créditos */
DELETE FROM Credito.CreditoCuotaPago WHERE IdCuota IN (SELECT IdCuota FROM #CU);
INSERT @resumen SELECT 'Credito.CreditoCuotaPago', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuotaAbono WHERE IdCuota IN (SELECT IdCuota FROM #CU);
INSERT @resumen SELECT 'Credito.CreditoCuotaAbono', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuotaMora WHERE IdCuota IN (SELECT IdCuota FROM #CU);
INSERT @resumen SELECT 'Credito.CreditoCuotaMora', @@ROWCOUNT;
DELETE FROM Credito.CreditoRefinanciacion WHERE IdPlanAmortizacionOriginal IN (SELECT IdPlanCuota FROM #PL) OR IdPlanAmortizacionNuevo IN (SELECT IdPlanCuota FROM #PL);
INSERT @resumen SELECT 'Credito.CreditoRefinanciacion', @@ROWCOUNT;
DELETE FROM Credito.CreditoPlanDetalleRubro WHERE IdPlanCuota IN (SELECT IdPlanCuota FROM #PL);
INSERT @resumen SELECT 'Credito.CreditoPlanDetalleRubro', @@ROWCOUNT;
DELETE FROM Credito.CreditoCuota WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoCuota', @@ROWCOUNT;
DELETE FROM Credito.CreditoDesembolso WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoDesembolso', @@ROWCOUNT;
DELETE FROM Credito.CreditoPlanAmortizacion WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoPlanAmortizacion', @@ROWCOUNT;
DELETE FROM Credito.CreditoResumen WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoResumen', @@ROWCOUNT;
DELETE FROM Credito.CreditoDocumento WHERE IdCredito IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoDocumento', @@ROWCOUNT;
DELETE FROM Credito.CreditoGarante WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoGarante', @@ROWCOUNT;
DELETE FROM Credito.CreditoSolicitudHistorialEstado WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoSolicitudHistorialEstado', @@ROWCOUNT;
DELETE FROM Credito.CreditoSolicitud WHERE IdSolicitud IN (SELECT IdSolicitud FROM #S);
INSERT @resumen SELECT 'Credito.CreditoSolicitud', @@ROWCOUNT;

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
DELETE FROM Cuentas.MovimientoTransaccion WHERE IdCuenta IN (SELECT IdCuenta FROM #C) OR IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Cuentas.MovimientoTransaccion', @@ROWCOUNT;

/* 4. Tarjetas */
DELETE FROM Tarjeta.CambioPINATMAplicado WHERE IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT @resumen SELECT 'Tarjeta.CambioPINATMAplicado', @@ROWCOUNT;
DELETE FROM Tarjeta.SolicitudAprobacionPendiente WHERE IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT @resumen SELECT 'Tarjeta.SolicitudAprobacionPendiente', @@ROWCOUNT;
DELETE FROM Tarjeta.EnviosTarjeta WHERE IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT @resumen SELECT 'Tarjeta.EnviosTarjeta', @@ROWCOUNT;
DELETE FROM Tarjeta.TarjetaHis WHERE IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT @resumen SELECT 'Tarjeta.TarjetaHis', @@ROWCOUNT;
DELETE FROM Transacciones.Transaccion WHERE IdTransaccion IN (SELECT IdTransaccion FROM #T);
INSERT @resumen SELECT 'Transacciones.Transaccion', @@ROWCOUNT;
DELETE FROM Tarjeta.Tarjeta WHERE IdTarjeta IN (SELECT IdTarjeta FROM #TJ);
INSERT @resumen SELECT 'Tarjeta.Tarjeta', @@ROWCOUNT;

/* 5. Cuentas */
DELETE h FROM Canal.CuposModHis h
JOIN Canal.CanalCupoClienteCustom c ON c.IdCanalCupo = h.IdCanalCupoCliente
WHERE c.IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Canal.CuposModHis', @@ROWCOUNT;
DELETE FROM Canal.CanalCupoClienteCustom WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Canal.CanalCupoClienteCustom', @@ROWCOUNT;
DELETE FROM Cuentas.CuentaAutorizado WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Cuentas.CuentaAutorizado', @@ROWCOUNT;
DELETE FROM Cuentas.CuentaEvento WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Cuentas.CuentaEvento', @@ROWCOUNT;
DELETE FROM Cuentas.Retencion WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Cuentas.Retencion', @@ROWCOUNT;
DELETE FROM Cuentas.Cuenta WHERE IdCuenta IN (SELECT IdCuenta FROM #C);
INSERT @resumen SELECT 'Cuentas.Cuenta', @@ROWCOUNT;

/* 6. Configuración de productos */
-- Las asignaciones por tipo (sin producto ni modelo) no dependen de los productos: se conservan
DELETE FROM Contabilidad.CuentaProducto WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'Contabilidad.CuentaProducto', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoCanalCupo WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoCanalCupo', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoComision WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoComision', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoRestriccion WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoRestriccion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoSeguro WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoSeguro', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoSistemaAmortizacion WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoSistemaAmortizacion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.ProductoTasaInteres WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ProductoTasaInteres', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.SecuenciaCuenta WHERE IdReglaNumeracion IN (SELECT IdReglaNumeracion FROM ProductosFinancieros.ReglaNumeracion WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP));
INSERT @resumen SELECT 'ProductosFinancieros.SecuenciaCuenta', @@ROWCOUNT;
UPDATE ProductosFinancieros.ReglaNumeracion SET IdReglaSecuencia = NULL WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
DELETE FROM ProductosFinancieros.ReglaNumeracion WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.ReglaNumeracion', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.SubProductoCondicion WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.SubProductoCondicion', @@ROWCOUNT;
-- Existe desde la migración 202612281800_par_i03_calendario_reglas_series
IF OBJECT_ID(N'ProductosFinancieros.SubProductoCalendario', N'U') IS NOT NULL
BEGIN
    DELETE FROM ProductosFinancieros.SubProductoCalendario WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
    INSERT @resumen SELECT 'ProductosFinancieros.SubProductoCalendario', @@ROWCOUNT;
END;
DELETE FROM Transacciones.ExoneracionComision WHERE IdProducto IN (SELECT IdProducto FROM #P) OR IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'Transacciones.ExoneracionComision', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.SubProducto WHERE IdSubProducto IN (SELECT IdSubProducto FROM #SP);
INSERT @resumen SELECT 'ProductosFinancieros.SubProducto', @@ROWCOUNT;
DELETE FROM ProductosFinancieros.Producto WHERE IdProducto IN (SELECT IdProducto FROM #P);
INSERT @resumen SELECT 'ProductosFinancieros.Producto', @@ROWCOUNT;

/* 6b. Cuentas del plan creadas para esos productos, si ya nada las usa */
DECLARE @cuentas TABLE (IdCuentaContable int PRIMARY KEY, CodigoCuenta varchar(30), Motivo varchar(60));
INSERT @cuentas
SELECT c.IdCuentaContable, c.CodigoCuenta,
       CASE WHEN c.EsCatalogoRegulador = 1 THEN 'Catálogo regulador'
            WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior = c.IdCuentaContable) THEN 'Tiene subcuentas'
            WHEN EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m WHERE m.IdCuentaContable = c.IdCuentaContable) THEN 'Tiene movimientos de otros asientos'
            WHEN EXISTS (SELECT 1 FROM E201.LineaReclasificacion r WHERE r.IdCuentaContable = c.IdCuentaContable) THEN 'Está en una reclasificación (corte E201)'
            WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentaProducto v WHERE v.IdCuentaContable = c.IdCuentaContable) THEN 'Asignada a otro rol'
            WHEN EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsientoDetalle d WHERE d.IdCuentaContable = c.IdCuentaContable)
              OR EXISTS (SELECT 1 FROM Contabilidad.PlantillaBoveda b WHERE c.IdCuentaContable IN (b.IdCuentaDebito, b.IdCuentaCredito)) THEN 'Usada en una plantilla'
            WHEN EXISTS (SELECT 1 FROM Transacciones.CategoriaServicio x WHERE x.IdCuentaContable = c.IdCuentaContable)
              OR EXISTS (SELECT 1 FROM Transacciones.Comisiones x WHERE x.IdCuentaContableIngreso = c.IdCuentaContable)
              OR EXISTS (SELECT 1 FROM Credito.Seguro x WHERE x.IdCuentaContable = c.IdCuentaContable)
              OR EXISTS (SELECT 1 FROM Credito.Impuesto x WHERE x.IdCuentaContable = c.IdCuentaContable)
              OR EXISTS (SELECT 1 FROM Boveda.SolicitudMovimientoBoveda x WHERE x.IdCuentaTransito = c.IdCuentaContable) THEN 'Usada en un catálogo'
       END
FROM Contabilidad.CuentasContables c
WHERE c.IdCuentaContable IN (SELECT IdCuentaContable FROM #CC);
DELETE FROM Contabilidad.CuentasContables
WHERE IdCuentaContable IN (SELECT IdCuentaContable FROM @cuentas WHERE Motivo IS NULL);
INSERT @resumen SELECT 'Contabilidad.CuentasContables (capital de productos borrados)', @@ROWCOUNT;
SELECT CodigoCuenta, ISNULL(Motivo, 'Borrada') AS Resultado FROM @cuentas ORDER BY CodigoCuenta;

/* 7. Tipos de crédito y tasas (se crean de nuevo con cada subproducto de crédito) */
DELETE FROM Credito.TasaInteres WHERE IdTasaInteres IN (SELECT IdTasaInteres FROM #TA);
INSERT @resumen SELECT 'Credito.TasaInteres', @@ROWCOUNT;
DELETE FROM Credito.TipoCreditoImpuesto WHERE IdTipoCredito IN (SELECT IdTipoCredito FROM #TC);
INSERT @resumen SELECT 'Credito.TipoCreditoImpuesto', @@ROWCOUNT;
DELETE FROM Credito.TipoCreditoSeguro WHERE IdTipoCredito IN (SELECT IdTipoCredito FROM #TC);
INSERT @resumen SELECT 'Credito.TipoCreditoSeguro', @@ROWCOUNT;
DELETE FROM Credito.TipoCredito WHERE IdTipoCredito IN (SELECT IdTipoCredito FROM #TC);
INSERT @resumen SELECT 'Credito.TipoCredito', @@ROWCOUNT;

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
-- Copiar este valor en @idsTarjetas de 02_borrar_tarjetas_seguridad.sql
SELECT '[' + ISNULL(STRING_AGG(CAST(IdTarjeta AS varchar(20)), ','), '') + ']' AS IdsTarjetas FROM #TJ;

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
DROP TABLE IF EXISTS #P;
DROP TABLE IF EXISTS #SP;
DROP TABLE IF EXISTS #TC;
DROP TABLE IF EXISTS #TA;
DROP TABLE IF EXISTS #C;
DROP TABLE IF EXISTS #TJ;
DROP TABLE IF EXISTS #S;
DROP TABLE IF EXISTS #CU;
DROP TABLE IF EXISTS #PL;
DROP TABLE IF EXISTS #CC;
