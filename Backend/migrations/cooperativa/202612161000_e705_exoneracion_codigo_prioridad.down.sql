/* Reversión de 202612161000 (solo fuera de producción). Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, N'Confirme la base destino de E7-05.', 1;
IF OBJECT_ID(N'Transacciones.ExoneracionComision', N'U') IS NULL
    RETURN;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Transacciones.ExoneracionComision')
           AND name = N'UX_ExoneracionComision_Codigo')
    DROP INDEX UX_ExoneracionComision_Codigo ON Transacciones.ExoneracionComision;
IF OBJECT_ID(N'Transacciones.CK_Exoneracion_Codigo', N'C') IS NOT NULL
    ALTER TABLE Transacciones.ExoneracionComision DROP CONSTRAINT CK_Exoneracion_Codigo;
IF OBJECT_ID(N'Transacciones.CK_Exoneracion_Prioridad', N'C') IS NOT NULL
    ALTER TABLE Transacciones.ExoneracionComision DROP CONSTRAINT CK_Exoneracion_Prioridad;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Prioridad') IS NOT NULL
BEGIN
    IF OBJECT_ID(N'Transacciones.DF_Exoneracion_Prioridad', N'D') IS NOT NULL
        ALTER TABLE Transacciones.ExoneracionComision DROP CONSTRAINT DF_Exoneracion_Prioridad;
    ALTER TABLE Transacciones.ExoneracionComision DROP COLUMN Prioridad;
END;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Codigo') IS NOT NULL
    ALTER TABLE Transacciones.ExoneracionComision DROP COLUMN Codigo;
COMMIT;
