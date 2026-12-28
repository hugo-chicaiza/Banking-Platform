/* Bitacora de plataforma: accesos denegados en los que no hay cooperativa resuelta.
   Solo insercion. Repetible. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
GO
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Auditoria.AccesoSinEntidad', N'U') IS NULL
    CREATE TABLE Auditoria.AccesoSinEntidad (
        IdAcceso bigint IDENTITY(1, 1) NOT NULL CONSTRAINT PK_AccesoSinEntidad PRIMARY KEY CLUSTERED,
        FechaHoraUTC datetime2(7) NOT NULL
            CONSTRAINT DF_AccesoSinEntidad_Fecha DEFAULT (SYSUTCDATETIME()),
        DireccionIP varchar(45) NULL,
        Descripcion varchar(500) NOT NULL,
        IdCorrelacion varchar(64) NULL
    );

EXEC(N'CREATE OR ALTER TRIGGER Auditoria.trg_AccesoSinEntidad_Inmutable
ON Auditoria.AccesoSinEntidad AFTER UPDATE, DELETE AS
BEGIN SET NOCOUNT ON; THROW 57201, N''La bitacora de auditoria no se modifica ni se elimina.'', 1; END');

IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
               AND name = N'multientidad' AND major_id = OBJECT_ID(N'Auditoria.AccesoSinEntidad'))
BEGIN
    DECLARE @grupo nvarchar(40) = N'T' + NCHAR(233) + N'cnica';
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = @grupo,
        @level0type = N'SCHEMA', @level0name = N'Auditoria',
        @level1type = N'TABLE', @level1name = N'AccesoSinEntidad';
END;

-- Sin el rol de aplicacion (aislamiento aun sin desplegar) no hay nada que conceder
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC sys.sp_executesql N'
    GRANT INSERT ON OBJECT::Auditoria.AccesoSinEntidad TO multientidad_aplicacion;';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
