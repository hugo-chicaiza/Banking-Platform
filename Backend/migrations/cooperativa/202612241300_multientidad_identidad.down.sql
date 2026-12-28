/* Reversion: quita IdOrganizacionWorkOS y devuelve IdEntidad a tinyint. Ejecutar despues de
   revertir los esquemas. Se niega si hay un id de organizacion cargado o un IdEntidad > 255. */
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

DECLARE @entidad int = OBJECT_ID(N'Organizacion.Entidad'), @agencia int = OBJECT_ID(N'Organizacion.Agencia');

IF COL_LENGTH(N'Organizacion.Entidad', N'IdOrganizacionWorkOS') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdOrganizacionWorkOS IS NOT NULL)
        THROW 57952, N''Hay un id de organizacion cargado; respaldelo y dejelo nulo antes de revertir.'', 1;';
    DROP INDEX IF EXISTS UX_Entidad_IdOrganizacionWorkOS ON Organizacion.Entidad;
    ALTER TABLE Organizacion.Entidad DROP COLUMN IdOrganizacionWorkOS;
END;

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id IN (@entidad, @agencia)
           AND name = N'IdEntidad' AND system_type_id = TYPE_ID(N'smallint'))
BEGIN
    IF EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad > 255)
       OR EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdEntidad > 255)
        THROW 57952, N'IdEntidad no cabe en tinyint.', 1;

    DECLARE @agrupada nvarchar(20) = (SELECT type_desc FROM sys.indexes WHERE object_id = @entidad AND is_primary_key = 1);
    DECLARE @dfEntidad sysname, @dfEntidadValor nvarchar(max), @sql nvarchar(max);
    SELECT @dfEntidad = d.name, @dfEntidadValor = d.definition FROM sys.default_constraints AS d
        JOIN sys.columns AS c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
        WHERE d.parent_object_id = @entidad AND c.name = N'IdEntidad';

    ALTER TABLE Organizacion.Agencia DROP CONSTRAINT FK_Agencia_Entidad;
    ALTER TABLE Organizacion.Agencia DROP CONSTRAINT IF EXISTS DF_Agencia_IdEntidad;
    IF @dfEntidad IS NOT NULL
    BEGIN
        SET @sql = N'ALTER TABLE Organizacion.Entidad DROP CONSTRAINT ' + QUOTENAME(@dfEntidad) + N';';
        EXEC sys.sp_executesql @sql;
    END;
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT CK_Entidad_UnaFila;
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT PK_Entidad;

    ALTER TABLE Organizacion.Entidad ALTER COLUMN IdEntidad tinyint NOT NULL;
    ALTER TABLE Organizacion.Agencia ALTER COLUMN IdEntidad tinyint NOT NULL;

    SET @sql = N'ALTER TABLE Organizacion.Entidad ADD CONSTRAINT PK_Entidad PRIMARY KEY ' + @agrupada + N' (IdEntidad);';
    EXEC sys.sp_executesql @sql;
    ALTER TABLE Organizacion.Entidad WITH CHECK ADD CONSTRAINT CK_Entidad_UnaFila CHECK (IdEntidad = 1);
    IF @dfEntidad IS NOT NULL
    BEGIN
        SET @sql = N'ALTER TABLE Organizacion.Entidad ADD CONSTRAINT ' + QUOTENAME(@dfEntidad)
            + N' DEFAULT ' + @dfEntidadValor + N' FOR IdEntidad;';
        EXEC sys.sp_executesql @sql;
    END;
    ALTER TABLE Organizacion.Agencia ADD CONSTRAINT DF_Agencia_IdEntidad DEFAULT (1) FOR IdEntidad;
    ALTER TABLE Organizacion.Agencia WITH CHECK ADD CONSTRAINT FK_Agencia_Entidad
        FOREIGN KEY (IdEntidad) REFERENCES Organizacion.Entidad (IdEntidad);
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
