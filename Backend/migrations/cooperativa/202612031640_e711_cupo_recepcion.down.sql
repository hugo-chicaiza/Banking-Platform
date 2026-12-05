SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57901, N'Confirme la base destino del cupo de recepción E7-11.', 1;

IF EXISTS (SELECT 1 FROM Transacciones.Transaccion
    WHERE TipoTransaccion='Transferencia_Enviada' AND IdCuentaDestino IS NOT NULL
      AND IdCanal IN (SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT')
      AND Estado='Completada')
    THROW 57901, N'Hay transferencias cuya recepción depende de este control.', 1;

DECLARE @procedimiento nvarchar(max)=OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion', N'P'));
DECLARE @cabecera int=CHARINDEX(N'PROCEDURE Transacciones.usp_AutorizarOperacion',@procedimiento);
DECLARE @antes nvarchar(max)=N'WHERE t.IdCuenta = @IdCuenta AND t.IdCanal = @IdCanal AND t.TipoTransaccion = @TipoTransaccion';
DECLARE @despues nvarchar(max)=N'WHERE ((t.IdCuenta = @IdCuenta AND t.TipoTransaccion = @TipoTransaccion)
                     OR (@TipoTransaccion = ''Transferencia_Recibida'' AND t.TipoTransaccion = ''Transferencia_Enviada''
                         AND t.IdCuentaDestino = @IdCuenta
                         AND EXISTS (SELECT 1 FROM Canal.Canal ca WHERE ca.IdCanal=t.IdCanal AND ca.CodigoCanal=''VENT'')))
                  AND t.IdCanal = @IdCanal';

IF CHARINDEX(@despues,@procedimiento)=0 AND CHARINDEX(@antes,@procedimiento)>0 RETURN;
IF @procedimiento IS NULL OR @cabecera=0
   OR CHARINDEX(@despues,@procedimiento)=0
    THROW 57901, N'El autorizador no coincide con la versión esperada de E7-11.', 1;

SET @procedimiento=REPLACE(@procedimiento,@despues,@antes);
SET @procedimiento=N'CREATE OR ALTER '+SUBSTRING(@procedimiento,@cabecera,LEN(@procedimiento));
EXEC sys.sp_executesql @procedimiento;
