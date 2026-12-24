SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 56116, N'Confirme la base cooperativa.', 1;

BEGIN TRANSACTION;
DECLARE @vista nvarchar(max)=OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.vw_TransaccionesSinAsiento',N'V'));
IF @vista IS NULL THROW 56116, N'Falta la vista T-07.', 1;
DECLARE @inicio int=CHARINDEX(N'SELECT t.IdTransaccion',@vista);
DECLARE @actual nvarchar(max)=REPLACE(REPLACE(REPLACE(REPLACE(
    SUBSTRING(@vista,@inicio,LEN(@vista)),N' ',N''),CHAR(13),N''),CHAR(10),N''),CHAR(9),N'');
IF CHARINDEX(N'/* E406 ATM compartida */',@vista)=0
BEGIN
    IF @inicio=0 OR @actual<>N'SELECTt.IdTransaccion,t.NumeroComprobante,t.TipoTransaccion,t.Monto,t.IdFechaContable,t.IdAgenciaFROMTransacciones.TransacciontJOINTransacciones.TipoTransaccionttONtt.CodigoTipo=t.TipoTransaccionWHEREt.EstadoIN(''Completada'',''Reversada'')ANDtt.AfectaSaldo=1ANDNOTEXISTS(SELECT1FROMContabilidad.MovimientosContablesmJOINContabilidad.AsientoContableaONa.IdAsientoContable=m.IdAsientoContableWHEREm.IdTransaccion=t.IdTransaccionANDa.EstadoIN(''CONTABILIZADO'',''REVERSADO''));'
        THROW 56116, N'Definición T-07 distinta. Revisar antes de migrar.', 1;
    EXEC sys.sp_executesql N'ALTER VIEW Contabilidad.vw_TransaccionesSinAsiento AS
/* E406 ATM compartida */
WITH Operaciones AS (
    -- El reverso conserva el tipo y referencia su propia operacion original.
    SELECT t.IdTransaccion Tx,t.IdTransaccionRelacionada Rel,t.TipoTransaccion Tipo,
           t.TipoOperacion Op,t.Estado,t.IdCuenta Cuenta,t.IdCuentaDestino Destino,
           t.IdFechaContable Dia,t.IdAgencia Agencia,t.Monto,t.IdCanal,t.IdATM,t.IdTarjeta
    FROM Transacciones.Transaccion t
    JOIN Canal.Canal c ON c.IdCanal=t.IdCanal AND c.CodigoCanal=''ATM''
    JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo=t.TipoTransaccion AND tt.AfectaSaldo=1
    WHERE t.TipoTransaccion IN (''Transferencia_Enviada'',''Transferencia_Recibida'')
      AND t.TipoOperacion IN (''Normal'',''Reverso'') AND t.Estado IN (''Completada'',''Reversada'')
      AND t.CodigoRespuesta=''00'' AND t.Monto>0
      AND (SELECT COUNT_BIG(*) FROM Cuentas.MovimientoTransaccion m WHERE m.IdTransaccion=t.IdTransaccion)=1
      AND EXISTS (SELECT 1 FROM Cuentas.MovimientoTransaccion m
          WHERE m.IdTransaccion=t.IdTransaccion AND m.IdCuenta=t.IdCuenta
            AND m.IdFechaContable=t.IdFechaContable AND m.Monto=t.Monto
            AND m.TipoMovimiento=CASE
                WHEN (t.TipoTransaccion=''Transferencia_Enviada'' AND t.TipoOperacion=''Normal'')
                  OR (t.TipoTransaccion=''Transferencia_Recibida'' AND t.TipoOperacion=''Reverso'')
                THEN ''D'' ELSE ''C'' END
            AND m.SaldoPosterior-m.SaldoAnterior=CASE WHEN m.TipoMovimiento=''D'' THEN -m.Monto ELSE m.Monto END)
), Pares AS (
    SELECT e.Tx Envio,r.Tx Recepcion,e.Cuenta Origen,r.Cuenta Destino,e.Dia,e.Agencia,e.Monto,
           e.Estado,e.IdCanal,e.IdATM,e.IdTarjeta
    FROM Operaciones e JOIN Operaciones r ON r.Rel=e.Tx AND r.Cuenta=e.Destino
        AND r.Dia=e.Dia AND r.Monto=e.Monto AND r.Estado=e.Estado
        AND r.IdCanal=e.IdCanal AND r.IdATM=e.IdATM AND r.IdTarjeta=e.IdTarjeta AND r.Agencia=e.Agencia
    WHERE e.Tipo=''Transferencia_Enviada'' AND e.Op=''Normal'' AND e.Rel IS NULL
      AND r.Tipo=''Transferencia_Recibida'' AND r.Op=''Normal'' AND r.Destino IS NULL
      AND e.Cuenta<>r.Cuenta
      AND NOT EXISTS (SELECT 1 FROM Transacciones.Transaccion z
          WHERE z.IdTransaccionRelacionada=e.Tx AND z.TipoTransaccion=r.Tipo
            AND z.TipoOperacion=''Normal'' AND z.Estado IN (''Completada'',''Reversada'')
            AND z.IdTransaccion<>r.Tx)
), Originales AS (
    SELECT p.*,a.IdAsientoContable Asiento,k.Debe,k.Haber
    FROM Pares p
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=p.Dia
    CROSS APPLY (
        -- CAPITAL vigente por lado. Rechazar empates en la prioridad mas especifica.
        SELECT MAX(CASE WHEN l.Lado=''D'' THEN k1.IdCuentaContable END) Debe,
               MAX(CASE WHEN l.Lado=''C'' THEN k1.IdCuentaContable END) Haber
        FROM (VALUES (''D'',p.Origen),(''C'',p.Destino)) l(Lado,Cuenta)
        CROSS APPLY (
            SELECT TOP (1) WITH TIES v.IdCuentaContable
            FROM Cuentas.Cuenta c
            JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=c.IdSubProducto
            JOIN ProductosFinancieros.Producto pr ON pr.IdProducto=s.IdProducto
            JOIN Contabilidad.ClaseCuentaProducto k ON k.IdTipoProducto=pr.IdTipoProducto
                AND k.CodigoRol=''CAPITAL'' AND k.Estado=''A'' AND k.Situacion IS NULL
                AND k.Condicion IS NULL AND k.Tramo IS NULL
            JOIN Contabilidad.CuentaProducto v ON v.IdClase=k.IdClase AND v.Estado=''A''
                AND v.VigenciaDesde<=f.Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=f.Fecha)
                AND (v.IdSubProducto=s.IdSubProducto OR (v.IdSubProducto IS NULL
                     AND (v.IdProducto=s.IdProducto OR v.IdProducto IS NULL)))
            WHERE c.IdCuenta=l.Cuenta
            ORDER BY CASE WHEN v.IdSubProducto=s.IdSubProducto THEN 1
                          WHEN v.IdProducto=s.IdProducto THEN 2 ELSE 3 END
        ) k1
        HAVING COUNT(*)=2 AND COUNT(DISTINCT l.Lado)=2
    ) k
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=p.Envio AND a.IdFechaContable=p.Dia
        AND a.IdAgencia=p.Agencia AND a.IdAsientoReversion IS NULL
        AND a.TotalDebito=p.Monto AND a.TotalCredito=p.Monto
        AND a.Estado=CASE WHEN p.Estado=''Completada'' THEN ''CONTABILIZADO'' ELSE ''REVERSADO'' END
    JOIN Contabilidad.PlantillaAsiento pl ON pl.IdPlantillaAsiento=a.IdPlantillaAsiento
        AND pl.CodigoPlantilla=''CUENTAS_TRANSFERENCIA_INTERNA''
    WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.AsientoContable z
          WHERE z.IdTransaccion IN (p.Envio,p.Recepcion) AND z.IdAsientoContable<>a.IdAsientoContable
            AND z.Estado IN (''CONTABILIZADO'',''REVERSADO''))
), Validadas AS (
    SELECT o.Envio,o.Recepcion,o.Asiento,x.RecibidaEspejo,x.AsientoEspejo
    FROM Originales o
    OUTER APPLY (
        SELECT e.Tx TxEspejo,r.Tx RecibidaEspejo,a.IdAsientoContable AsientoEspejo
        FROM Operaciones e
        JOIN Operaciones r ON r.Rel=o.Recepcion AND r.Tipo=''Transferencia_Recibida'' AND r.Op=''Reverso''
        AND e.Rel=o.Envio AND e.Tipo=''Transferencia_Enviada'' AND e.Op=''Reverso''
            AND e.Cuenta=o.Origen AND e.Destino=o.Destino AND e.Monto=o.Monto AND e.Estado=''Completada''
            AND e.IdATM=o.IdATM AND e.IdCanal=o.IdCanal AND e.IdTarjeta=o.IdTarjeta AND e.Agencia=o.Agencia
            AND r.Cuenta=o.Destino AND r.Destino IS NULL AND r.Monto=o.Monto AND r.Estado=''Completada''
            AND r.IdATM=o.IdATM AND r.IdCanal=o.IdCanal AND r.IdTarjeta=o.IdTarjeta AND r.Agencia=o.Agencia
            AND r.Dia=e.Dia
        JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=e.Tx AND a.IdAsientoReversion=o.Asiento
            AND a.Estado=''CONTABILIZADO'' AND a.IdFechaContable=e.Dia AND a.IdAgencia=o.Agencia
            AND a.TotalDebito=o.Monto AND a.TotalCredito=o.Monto
        WHERE o.Estado=''Reversada''
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.AsientoContable z
              WHERE (z.IdAsientoReversion=o.Asiento OR z.IdTransaccion IN (e.Tx,r.Tx))
                AND z.IdAsientoContable<>a.IdAsientoContable AND z.Estado IN (''CONTABILIZADO'',''REVERSADO''))
    ) x
    WHERE (o.Estado=''Completada'' OR x.AsientoEspejo IS NOT NULL)
      AND NOT EXISTS (SELECT 1 FROM Transacciones.Transaccion z
          WHERE z.IdTransaccionRelacionada IN (o.Envio,o.Recepcion) AND z.TipoOperacion=''Reverso''
            AND z.Estado IN (''Completada'',''Reversada'')
            AND (x.TxEspejo IS NULL OR z.IdTransaccion NOT IN (x.TxEspejo,x.RecibidaEspejo)))
      AND NOT EXISTS (SELECT 1 FROM Contabilidad.AsientoContable z
          WHERE z.IdAsientoReversion=o.Asiento AND z.Estado IN (''CONTABILIZADO'',''REVERSADO'')
            AND x.AsientoEspejo IS NULL)
      -- Dos lineas exactas por asiento. El espejo invierte las cuentas originales.
      AND NOT EXISTS (
          SELECT 1
          FROM (VALUES (o.Asiento,o.Envio,o.Debe,o.Haber),
                       (x.AsientoEspejo,x.TxEspejo,o.Haber,o.Debe)) b(Id,Tx,Debe,Haber)
          WHERE b.Id IS NOT NULL AND (
              (SELECT COUNT_BIG(*) FROM Contabilidad.MovimientosContables m WHERE m.IdAsientoContable=b.Id)<>2
              OR NOT EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
                  WHERE m.IdAsientoContable=b.Id AND m.IdTransaccion=b.Tx AND m.Monto=o.Monto
                    AND m.IdAgencia=o.Agencia AND m.TipoMovimiento=''DEBITO'' AND m.IdCuentaContable=b.Debe)
              OR NOT EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
                  WHERE m.IdAsientoContable=b.Id AND m.IdTransaccion=b.Tx AND m.Monto=o.Monto
                    AND m.IdAgencia=o.Agencia AND m.TipoMovimiento=''CREDITO'' AND m.IdCuentaContable=b.Haber)
          )
      )
)
SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Monto, t.IdFechaContable, t.IdAgencia
    FROM Transacciones.Transaccion t
    JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
    WHERE t.Estado IN (''Completada'',''Reversada'')
      AND tt.AfectaSaldo = 1
      AND NOT EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
                      JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = m.IdAsientoContable
                      WHERE m.IdTransaccion = t.IdTransaccion AND a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
                        -- Una linea aislada de la enviada no prueba un asiento propio de la recibida.
                        AND (t.TipoTransaccion<>''Transferencia_Recibida'' OR a.IdTransaccion=t.IdTransaccion
                             OR NOT EXISTS (SELECT 1 FROM Canal.Canal c
                                 WHERE c.IdCanal=t.IdCanal AND c.CodigoCanal=''ATM'')))
      AND NOT EXISTS (SELECT 1 FROM Validadas v
                      WHERE t.IdTransaccion IN (v.Recepcion,v.RecibidaEspejo));';
END;
COMMIT TRANSACTION;
