SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 56116, N'Confirme la base cooperativa.', 1;

BEGIN TRANSACTION;
DECLARE @vista nvarchar(max)=OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.vw_TransaccionesSinAsiento',N'V'));
IF @vista IS NULL THROW 56116, N'Falta la vista T-07.', 1;
IF CHARINDEX(N'/* E406 ATM compartida */',@vista)>0
BEGIN
    IF HASHBYTES('SHA2_256', REPLACE(SUBSTRING(@vista,CHARINDEX(N'/* E406 ATM compartida */',@vista),LEN(@vista)),CHAR(13),N''))<>0x9B85C6102C9C6A08969226E8116C2B2121A8ECEDDC92D59A261388ACB9B410C6
        THROW 56116, N'La vista cambió después de E4-06. Revisar antes de revertir.', 1;
    EXEC sys.sp_executesql N'ALTER VIEW Contabilidad.vw_TransaccionesSinAsiento AS
SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Monto, t.IdFechaContable, t.IdAgencia
    FROM Transacciones.Transaccion t
    JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
    WHERE t.Estado IN (''Completada'',''Reversada'')
      AND tt.AfectaSaldo = 1
      AND NOT EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
                      JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = m.IdAsientoContable
                      WHERE m.IdTransaccion = t.IdTransaccion AND a.Estado IN (''CONTABILIZADO'',''REVERSADO''));';
END;
COMMIT TRANSACTION;
