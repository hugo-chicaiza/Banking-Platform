SET XACT_ABORT ON;
BEGIN TRANSACTION;
DECLARE @idSIS int=(
    SELECT CONVERT(int,value) FROM sys.extended_properties
    WHERE class=1 AND major_id=OBJECT_ID(N'Transacciones.TipoTransaccionCanal')
      AND minor_id=0 AND name=N'E7401_SIS_Creado'
);
DROP TABLE IF EXISTS Transacciones.TipoTransaccionCanal;
DELETE Canal.Canal
WHERE IdCanal=@idSIS AND CodigoCanal='SIS'
  AND NOT EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE IdCanal=@idSIS);
COMMIT;
