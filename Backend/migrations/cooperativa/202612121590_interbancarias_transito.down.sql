SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58250,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.InterbancariaResolucion',N'U') IS NOT NULL
BEGIN
    IF EXISTS(SELECT 1 FROM Transacciones.InterbancariaResolucion WITH(TABLOCKX,HOLDLOCK))
       OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaTransitoAuxiliar WITH(TABLOCKX,HOLDLOCK))
       OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaTransitoConciliacion WITH(TABLOCKX,HOLDLOCK))
        THROW 58252,N'La reversión eliminaría evidencia o configuración de tránsito.',1;
    DROP TABLE Transacciones.InterbancariaTransitoDiferencia,Transacciones.InterbancariaTransitoConciliacion,
               Transacciones.InterbancariaResolucion,Transacciones.InterbancariaTransitoAuxiliar;
END;
COMMIT TRANSACTION;
