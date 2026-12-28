/* Multientidad, fase 1: IdEntidad de Organizacion.Entidad y Organizacion.Agencia pasa a
   smallint con las mismas claves, y Entidad recibe IdOrganizacionWorkOS (nula; el valor se
   carga fuera del repositorio). CK_Entidad_UnaFila se conserva. Repetible. */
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

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL OR OBJECT_ID(N'Organizacion.Agencia', N'U') IS NULL
    THROW 57950, N'Faltan Organizacion.Entidad u Organizacion.Agencia.', 1;

DECLARE @entidad int = OBJECT_ID(N'Organizacion.Entidad'), @agencia int = OBJECT_ID(N'Organizacion.Agencia');

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id IN (@entidad, @agencia)
           AND name = N'IdEntidad' AND system_type_id = TYPE_ID(N'tinyint'))
BEGIN
    -- Solo se rehacen las dependencias conocidas; cualquier otra detiene la migracion.
    IF (SELECT COUNT(*) FROM sys.foreign_keys WHERE referenced_object_id = @entidad) <> 1
       OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE referenced_object_id = @entidad
            AND parent_object_id = @agencia AND name = N'FK_Agencia_Entidad'
            AND delete_referential_action = 0 AND update_referential_action = 0)
        THROW 57950, N'Claves foraneas hacia Organizacion.Entidad distintas de las esperadas.', 1;
    IF EXISTS (SELECT 1 FROM sys.index_columns AS ic
            JOIN sys.indexes AS i ON i.object_id = ic.object_id AND i.index_id = ic.index_id
            JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
            WHERE ic.object_id IN (@entidad, @agencia) AND c.name = N'IdEntidad' AND i.name <> N'PK_Entidad')
        THROW 57950, N'Hay indices sobre IdEntidad distintos de PK_Entidad.', 1;
    IF (SELECT COUNT(*) FROM sys.index_columns AS ic
            JOIN sys.indexes AS i ON i.object_id = ic.object_id AND i.index_id = ic.index_id
            WHERE i.object_id = @entidad AND i.name = N'PK_Entidad' AND i.is_primary_key = 1) <> 1
        THROW 57950, N'PK_Entidad no es la clave primaria de una columna esperada.', 1;
    IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE parent_object_id = @entidad AND name = N'CK_Entidad_UnaFila')
       OR EXISTS (SELECT 1 FROM sys.check_constraints WHERE parent_object_id IN (@entidad, @agencia)
            AND definition LIKE N'%IdEntidad%' AND name <> N'CK_Entidad_UnaFila')
        THROW 57950, N'Restricciones CHECK sobre IdEntidad distintas de las esperadas.', 1;

    DECLARE @agrupada nvarchar(20) = (SELECT type_desc FROM sys.indexes WHERE object_id = @entidad AND is_primary_key = 1);
    DECLARE @dfEntidad sysname, @dfEntidadValor nvarchar(max), @dfAgencia sysname, @sql nvarchar(max);
    SELECT @dfEntidad = d.name, @dfEntidadValor = d.definition FROM sys.default_constraints AS d
        JOIN sys.columns AS c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
        WHERE d.parent_object_id = @entidad AND c.name = N'IdEntidad';
    SELECT @dfAgencia = d.name FROM sys.default_constraints AS d
        JOIN sys.columns AS c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
        WHERE d.parent_object_id = @agencia AND c.name = N'IdEntidad';

    ALTER TABLE Organizacion.Agencia DROP CONSTRAINT FK_Agencia_Entidad;
    IF @dfAgencia IS NOT NULL
    BEGIN
        SET @sql = N'ALTER TABLE Organizacion.Agencia DROP CONSTRAINT ' + QUOTENAME(@dfAgencia) + N';';
        EXEC sys.sp_executesql @sql;
    END;
    IF @dfEntidad IS NOT NULL
    BEGIN
        SET @sql = N'ALTER TABLE Organizacion.Entidad DROP CONSTRAINT ' + QUOTENAME(@dfEntidad) + N';';
        EXEC sys.sp_executesql @sql;
    END;
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT CK_Entidad_UnaFila;
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT PK_Entidad;

    ALTER TABLE Organizacion.Entidad ALTER COLUMN IdEntidad smallint NOT NULL;
    ALTER TABLE Organizacion.Agencia ALTER COLUMN IdEntidad smallint NOT NULL;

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

IF COL_LENGTH(N'Organizacion.Entidad', N'IdOrganizacionWorkOS') IS NULL
    ALTER TABLE Organizacion.Entidad ADD IdOrganizacionWorkOS varchar(64) COLLATE Latin1_General_100_BIN2 NULL;
IF INDEXPROPERTY(@entidad, N'UX_Entidad_IdOrganizacionWorkOS', 'IndexID') IS NULL
    EXEC sys.sp_executesql N'CREATE UNIQUE INDEX UX_Entidad_IdOrganizacionWorkOS
        ON Organizacion.Entidad (IdOrganizacionWorkOS) WHERE IdOrganizacionWorkOS IS NOT NULL;';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
