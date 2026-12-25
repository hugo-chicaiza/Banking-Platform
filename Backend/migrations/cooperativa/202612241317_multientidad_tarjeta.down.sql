/* Reversion de multientidad, fase 1: CooperativaDB, esquema Tarjeta. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Tarjeta].[BIN]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[BIN] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.BIN tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[BIN] DROP CONSTRAINT IF EXISTS [DF_BIN_IdEntidad];
    ALTER TABLE [Tarjeta].[BIN] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjeta].[CambioPINATMAplicado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[CambioPINATMAplicado] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.CambioPINATMAplicado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[CambioPINATMAplicado] DROP CONSTRAINT IF EXISTS [DF_CambioPINATMAplicado_IdEntidad];
    ALTER TABLE [Tarjeta].[CambioPINATMAplicado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjeta].[EnviosTarjeta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[EnviosTarjeta] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.EnviosTarjeta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[EnviosTarjeta] DROP CONSTRAINT IF EXISTS [DF_EnviosTarjeta_IdEntidad];
    ALTER TABLE [Tarjeta].[EnviosTarjeta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjeta].[SolicitudAprobacionPendiente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[SolicitudAprobacionPendiente] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.SolicitudAprobacionPendiente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[SolicitudAprobacionPendiente] DROP CONSTRAINT IF EXISTS [DF_SolicitudAprobacionPendiente_IdEntidad];
    ALTER TABLE [Tarjeta].[SolicitudAprobacionPendiente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjeta].[Tarjeta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[Tarjeta] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.Tarjeta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[Tarjeta] DROP CONSTRAINT IF EXISTS [DF_Tarjeta_IdEntidad];
    ALTER TABLE [Tarjeta].[Tarjeta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Tarjeta].[TarjetaHis]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Tarjeta].[TarjetaHis] WHERE IdEntidad <> 1) THROW 57952, N''Tarjeta.TarjetaHis tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Tarjeta].[TarjetaHis] DROP CONSTRAINT IF EXISTS [DF_TarjetaHis_IdEntidad];
    ALTER TABLE [Tarjeta].[TarjetaHis] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'BIN', N'Propia'),
    (N'CambioPINATMAplicado', N'Propia'),
    (N'EnviosTarjeta', N'Propia'),
    (N'SolicitudAprobacionPendiente', N'Propia'),
    (N'Tarjeta', N'Propia'),
    (N'TarjetaHis', N'Propia'),
    (N'TransicionEstado', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Tarjeta'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
