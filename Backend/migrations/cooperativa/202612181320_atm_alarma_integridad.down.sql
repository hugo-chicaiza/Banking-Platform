/* Reversa de la alarma de integridad en ATM.CuadreATM (solo sin registros con alarma). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57630, 'Falta confirmar la base destino de la alarma de integridad ATM.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57630, 'La migracion requiere CooperativaDB.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH(N'ATM.CuadreATM', N'AlarmaIntegridad') IS NOT NULL
       AND EXISTS (
           SELECT 1 FROM ATM.CuadreATM
           WHERE AlarmaIntegridad = 1
              OR EstadoCuadre = 'ALERTA_INTEGRIDAD'
              OR SaldoGavetasArqueo IS NOT NULL
              OR SaldoFisicoDeclarado IS NOT NULL
       )
        THROW 57631, 'Hay cuadres con alarma de integridad registrada.', 1;

    IF OBJECT_ID(N'ATM.CK_CuadreATM_AlarmaIntegridad', N'C') IS NOT NULL
        ALTER TABLE ATM.CuadreATM DROP CONSTRAINT CK_CuadreATM_AlarmaIntegridad;

    IF OBJECT_ID(N'ATM.CK_CuadreATM_DobleCustodia', N'C') IS NOT NULL
       AND EXISTS (
           SELECT 1 FROM sys.check_constraints
           WHERE parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
             AND name = N'CK_CuadreATM_DobleCustodia'
             AND definition LIKE N'%ALERTA_INTEGRIDAD%'
       )
    BEGIN
        ALTER TABLE ATM.CuadreATM DROP CONSTRAINT CK_CuadreATM_DobleCustodia;
        ALTER TABLE ATM.CuadreATM WITH NOCHECK ADD CONSTRAINT CK_CuadreATM_DobleCustodia CHECK (
            EstadoCuadre IN ('PENDIENTE_ARQUEO', 'ANULADO')
            OR (IdAutorizadoPor IS NOT NULL AND IdAutorizadoPor <> IdUsuarioResponsable)
        );
    END;

    IF OBJECT_ID(N'ATM.CK_CuadreATM_Estado', N'C') IS NOT NULL
    BEGIN
        ALTER TABLE ATM.CuadreATM DROP CONSTRAINT CK_CuadreATM_Estado;
        ALTER TABLE ATM.CuadreATM WITH NOCHECK ADD CONSTRAINT CK_CuadreATM_Estado CHECK (
            EstadoCuadre IN ('PENDIENTE_ARQUEO', 'CUADRADO', 'CON_DIFERENCIA', 'EN_REVISION', 'CERRADO', 'ANULADO')
        );
    END;

    IF OBJECT_ID(N'ATM.DF_CuadreATM_AlarmaIntegridad', N'D') IS NOT NULL
        ALTER TABLE ATM.CuadreATM DROP CONSTRAINT DF_CuadreATM_AlarmaIntegridad;
    IF COL_LENGTH(N'ATM.CuadreATM', N'SaldoFisicoDeclarado') IS NOT NULL
        ALTER TABLE ATM.CuadreATM DROP COLUMN SaldoFisicoDeclarado;
    IF COL_LENGTH(N'ATM.CuadreATM', N'SaldoGavetasArqueo') IS NOT NULL
        ALTER TABLE ATM.CuadreATM DROP COLUMN SaldoGavetasArqueo;
    IF COL_LENGTH(N'ATM.CuadreATM', N'AlarmaIntegridad') IS NOT NULL
        ALTER TABLE ATM.CuadreATM DROP COLUMN AlarmaIntegridad;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
