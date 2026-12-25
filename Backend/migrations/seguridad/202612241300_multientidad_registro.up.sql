/* Multientidad, fase 1: registro de entidades de SeguridadDB (no hay claves entre bases).
   La fila 1 es la entidad actual; IdOrganizacionWorkOS se carga fuera del repositorio.
   Repetible. */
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

IF SCHEMA_ID(N'Organizacion') IS NULL
    THROW 57950, N'Falta el esquema Organizacion (requiere SeguridadDB).', 1;

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
    CREATE TABLE Organizacion.Entidad (
        IdEntidad smallint NOT NULL CONSTRAINT PK_Entidad PRIMARY KEY CLUSTERED,
        IdOrganizacionWorkOS varchar(64) COLLATE Latin1_General_100_BIN2 NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_Entidad_Estado DEFAULT ('A')
            CONSTRAINT CK_Entidad_Estado CHECK (Estado IN ('A', 'I'))
    );

EXEC sys.sp_executesql N'
IF INDEXPROPERTY(OBJECT_ID(N''Organizacion.Entidad''), N''UX_Entidad_IdOrganizacionWorkOS'', ''IndexID'') IS NULL
    CREATE UNIQUE INDEX UX_Entidad_IdOrganizacionWorkOS
        ON Organizacion.Entidad (IdOrganizacionWorkOS) WHERE IdOrganizacionWorkOS IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad = 1)
    INSERT INTO Organizacion.Entidad (IdEntidad) VALUES (1);';

IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
               AND name = N'multientidad' AND major_id = OBJECT_ID(N'Organizacion.Entidad'))
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Registro de entidades',
        @level0type = N'SCHEMA', @level0name = N'Organizacion', @level1type = N'TABLE', @level1name = N'Entidad';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
