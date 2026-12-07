SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57683, 'Confirme CooperativaDB para validar evidencias de desembolso.', 1;
IF OBJECT_ID(N'Credito.CreditoEvidenciaDesembolso', N'U') IS NULL
    THROW 57683, 'Falta la migracion de evidencias E9-07.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso',N'ValidadoPor') IS NULL
    ALTER TABLE Credito.CreditoEvidenciaDesembolso ADD ValidadoPor int NULL, ValidadoUTC datetime2 NULL;
IF OBJECT_ID(N'Credito.CK_E908_ValidacionEvidencia',N'C') IS NULL
    EXEC(N'ALTER TABLE Credito.CreditoEvidenciaDesembolso WITH CHECK ADD CONSTRAINT CK_E908_ValidacionEvidencia
        CHECK ((ValidadoPor IS NULL AND ValidadoUTC IS NULL)
               OR (ValidadoPor IS NOT NULL AND ValidadoPor>0 AND ValidadoUTC IS NOT NULL AND ValidadoPor<>RegistradoPor));');
COMMIT TRANSACTION;
