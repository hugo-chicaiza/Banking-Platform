/* Reversion: Credito.Impuesto y Transacciones.CategoriaServicio vuelven a Comun, sin IdEntidad. Antes:
   retirar las politicas de la fase 4 y revertir la fase 3. */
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
DECLARE @sql nvarchar(max), @comun nvarchar(10) = N'Com' + NCHAR(250) + N'n';

IF COL_LENGTH(N'[Credito].[Impuesto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[Impuesto] WHERE IdEntidad <> 1)
        THROW 57998, N''Hay datos de otra entidad: no se puede revertir.'', 1;';
    SET @sql = (SELECT N'ALTER TABLE [Credito].[Impuesto] DROP CONSTRAINT ' + QUOTENAME(d.name) + N';'
        FROM sys.default_constraints AS d
        JOIN sys.columns AS c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
        WHERE d.parent_object_id = OBJECT_ID(N'[Credito].[Impuesto]') AND c.name = N'IdEntidad');
    EXEC sys.sp_executesql @sql;
    EXEC sys.sp_executesql N'ALTER TABLE [Credito].[Impuesto] DROP COLUMN IdEntidad;';
END;
EXEC sys.sp_updateextendedproperty @name = N'multientidad', @value = @comun,
    @level0type = N'SCHEMA', @level0name = N'Credito', @level1type = N'TABLE', @level1name = N'Impuesto';

IF COL_LENGTH(N'[Transacciones].[CategoriaServicio]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[CategoriaServicio] WHERE IdEntidad <> 1)
        THROW 57998, N''Hay datos de otra entidad: no se puede revertir.'', 1;';
    SET @sql = (SELECT N'ALTER TABLE [Transacciones].[CategoriaServicio] DROP CONSTRAINT ' + QUOTENAME(d.name) + N';'
        FROM sys.default_constraints AS d
        JOIN sys.columns AS c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
        WHERE d.parent_object_id = OBJECT_ID(N'[Transacciones].[CategoriaServicio]') AND c.name = N'IdEntidad');
    EXEC sys.sp_executesql @sql;
    EXEC sys.sp_executesql N'ALTER TABLE [Transacciones].[CategoriaServicio] DROP COLUMN IdEntidad;';
END;
EXEC sys.sp_updateextendedproperty @name = N'multientidad', @value = @comun,
    @level0type = N'SCHEMA', @level0name = N'Transacciones', @level1type = N'TABLE', @level1name = N'CategoriaServicio';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
