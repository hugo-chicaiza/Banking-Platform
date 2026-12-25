/* Reversion de multientidad, fase 1: SeguridadDB, esquema Tarjetas. Se niega si alguna fila es de
   una entidad distinta de 1. */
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
IF COL_LENGTH(N'[Tarjetas].[CambioPINATMOperacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjetas].[CambioPINATMOperacion] WHERE IdEntidad <> 1) THROW 57952, N''Tarjetas.CambioPINATMOperacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjetas].[CambioPINATMOperacion] DROP CONSTRAINT IF EXISTS [DF_CambioPINATMOperacion_IdEntidad];
    ALTER TABLE [Tarjetas].[CambioPINATMOperacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjetas].[TarjetaDatosSeguros]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjetas].[TarjetaDatosSeguros] WHERE IdEntidad <> 1) THROW 57952, N''Tarjetas.TarjetaDatosSeguros tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjetas].[TarjetaDatosSeguros] DROP CONSTRAINT IF EXISTS [DF_TarjetaDatosSeguros_IdEntidad];
    ALTER TABLE [Tarjetas].[TarjetaDatosSeguros] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjetas].[TarjetaNumeroCifrado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjetas].[TarjetaNumeroCifrado] WHERE IdEntidad <> 1) THROW 57952, N''Tarjetas.TarjetaNumeroCifrado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjetas].[TarjetaNumeroCifrado] DROP CONSTRAINT IF EXISTS [DF_TarjetaNumeroCifrado_IdEntidad];
    ALTER TABLE [Tarjetas].[TarjetaNumeroCifrado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjetas].[TarjetaPIN]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjetas].[TarjetaPIN] WHERE IdEntidad <> 1) THROW 57952, N''Tarjetas.TarjetaPIN tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjetas].[TarjetaPIN] DROP CONSTRAINT IF EXISTS [DF_TarjetaPIN_IdEntidad];
    ALTER TABLE [Tarjetas].[TarjetaPIN] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'CambioPINATMOperacion', N'Propia'),
    (N'TarjetaDatosSeguros', N'Propia'),
    (N'TarjetaNumeroCifrado', N'Propia'),
    (N'TarjetaPIN', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Tarjetas'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
