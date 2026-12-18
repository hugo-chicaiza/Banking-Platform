/* Alarma de integridad en el arqueo de cuadres de ATM (CooperativaDB).
   Agrega AlarmaIntegridad, SaldoGavetasArqueo y SaldoFisicoDeclarado a ATM.CuadreATM,
   habilita el estado ALERTA_INTEGRIDAD en el CHECK de EstadoCuadre y lo exime de
   IdAutorizadoPor en CK_CuadreATM_DobleCustodia porque el arqueo queda rechazado.
   Idempotente. Reversión: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57630, 'Falta confirmar la base destino de la alarma de integridad ATM.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57630, 'La migracion requiere CooperativaDB.', 1;
IF OBJECT_ID(N'ATM.CuadreATM', N'U') IS NULL
    THROW 57630, 'Falta ATM.CuadreATM.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH(N'ATM.CuadreATM', N'AlarmaIntegridad') IS NULL
        ALTER TABLE ATM.CuadreATM
            ADD AlarmaIntegridad bit NOT NULL
            CONSTRAINT DF_CuadreATM_AlarmaIntegridad DEFAULT (0);
    IF COL_LENGTH(N'ATM.CuadreATM', N'SaldoGavetasArqueo') IS NULL
        ALTER TABLE ATM.CuadreATM ADD SaldoGavetasArqueo decimal(18,2) NULL;
    IF COL_LENGTH(N'ATM.CuadreATM', N'SaldoFisicoDeclarado') IS NULL
        ALTER TABLE ATM.CuadreATM ADD SaldoFisicoDeclarado decimal(18,2) NULL;

    DECLARE @ck_estado sysname;
    SELECT TOP (1) @ck_estado = cc.name
    FROM sys.check_constraints AS cc
    WHERE cc.parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
      AND cc.definition LIKE N'%EstadoCuadre%'
      AND cc.definition LIKE N'%PENDIENTE_ARQUEO%'
      AND cc.definition NOT LIKE N'%IdAutorizadoPor%'
      AND cc.name NOT IN (N'CK_CuadreATM_Cierre', N'CK_CuadreATM_AlarmaIntegridad');

    IF @ck_estado IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
          AND name = @ck_estado
          AND definition LIKE N'%ALERTA_INTEGRIDAD%'
    )
    BEGIN
        DECLARE @drop_estado nvarchar(400) = N'ALTER TABLE ATM.CuadreATM DROP CONSTRAINT ' + QUOTENAME(@ck_estado);
        EXEC sys.sp_executesql @drop_estado;
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
          AND definition LIKE N'%EstadoCuadre%'
          AND definition LIKE N'%PENDIENTE_ARQUEO%'
          AND definition LIKE N'%ALERTA_INTEGRIDAD%'
          AND definition NOT LIKE N'%IdAutorizadoPor%'
    )
        EXEC(N'ALTER TABLE ATM.CuadreATM ADD CONSTRAINT CK_CuadreATM_Estado CHECK (
            EstadoCuadre IN (''PENDIENTE_ARQUEO'',''CUADRADO'',''CON_DIFERENCIA'',''EN_REVISION'',''CERRADO'',''ANULADO'',''ALERTA_INTEGRIDAD''))');

    DECLARE @ck_custodia sysname;
    SELECT TOP (1) @ck_custodia = cc.name
    FROM sys.check_constraints AS cc
    WHERE cc.parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
      AND cc.definition LIKE N'%IdAutorizadoPor%'
      AND cc.definition LIKE N'%IdUsuarioResponsable%'
      AND cc.name <> N'CK_CuadreATM_Cierre';

    IF @ck_custodia IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID(N'ATM.CuadreATM')
          AND name = @ck_custodia
          AND definition LIKE N'%ALERTA_INTEGRIDAD%'
    )
    BEGIN
        DECLARE @drop_custodia nvarchar(400) = N'ALTER TABLE ATM.CuadreATM DROP CONSTRAINT ' + QUOTENAME(@ck_custodia);
        EXEC sys.sp_executesql @drop_custodia;
        EXEC(N'ALTER TABLE ATM.CuadreATM WITH NOCHECK ADD CONSTRAINT CK_CuadreATM_DobleCustodia CHECK (
            EstadoCuadre IN (''PENDIENTE_ARQUEO'',''ANULADO'',''ALERTA_INTEGRIDAD'')
            OR (IdAutorizadoPor IS NOT NULL AND IdAutorizadoPor <> IdUsuarioResponsable))');
    END;

    IF OBJECT_ID(N'ATM.CK_CuadreATM_AlarmaIntegridad', N'C') IS NULL
        EXEC(N'ALTER TABLE ATM.CuadreATM ADD CONSTRAINT CK_CuadreATM_AlarmaIntegridad CHECK (
            (AlarmaIntegridad = 0 AND SaldoGavetasArqueo IS NULL AND SaldoFisicoDeclarado IS NULL
                AND EstadoCuadre <> ''ALERTA_INTEGRIDAD'')
            OR (AlarmaIntegridad = 1 AND SaldoGavetasArqueo IS NOT NULL AND SaldoFisicoDeclarado IS NOT NULL
                AND EstadoCuadre = ''ALERTA_INTEGRIDAD''
                AND SaldoFinalFisico IS NULL AND Diferencia IS NULL
                AND ConteoMaquina IS NULL AND IdAutorizadoPor IS NULL))');

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
