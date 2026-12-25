/* Reversion de multientidad, fase 1: CooperativaDB, esquema Boveda. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Boveda].[ArqueoBoveda]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[ArqueoBoveda] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.ArqueoBoveda tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[ArqueoBoveda] DROP CONSTRAINT IF EXISTS [DF_ArqueoBoveda_IdEntidad];
    ALTER TABLE [Boveda].[ArqueoBoveda] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[ArqueoBovedaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[ArqueoBovedaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.ArqueoBovedaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[ArqueoBovedaDenominacion] DROP CONSTRAINT IF EXISTS [DF_ArqueoBovedaDenominacion_IdEntidad];
    ALTER TABLE [Boveda].[ArqueoBovedaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[BilleteSerie]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[BilleteSerie] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.BilleteSerie tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[BilleteSerie] DROP CONSTRAINT IF EXISTS [DF_BilleteSerie_IdEntidad];
    ALTER TABLE [Boveda].[BilleteSerie] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[Boveda]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[Boveda] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.Boveda tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[Boveda] DROP CONSTRAINT IF EXISTS [DF_Boveda_IdEntidad];
    ALTER TABLE [Boveda].[Boveda] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[BovedaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[BovedaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.BovedaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[BovedaDenominacion] DROP CONSTRAINT IF EXISTS [DF_BovedaDenominacion_IdEntidad];
    ALTER TABLE [Boveda].[BovedaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[CupoSolicitudMovimiento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[CupoSolicitudMovimiento] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.CupoSolicitudMovimiento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[CupoSolicitudMovimiento] DROP CONSTRAINT IF EXISTS [DF_CupoSolicitudMovimiento_IdEntidad];
    ALTER TABLE [Boveda].[CupoSolicitudMovimiento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[MovimientoBoveda]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[MovimientoBoveda] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.MovimientoBoveda tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[MovimientoBoveda] DROP CONSTRAINT IF EXISTS [DF_MovimientoBoveda_IdEntidad];
    ALTER TABLE [Boveda].[MovimientoBoveda] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[MovimientoBovedaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[MovimientoBovedaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.MovimientoBovedaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[MovimientoBovedaDenominacion] DROP CONSTRAINT IF EXISTS [DF_MovimientoBovedaDenominacion_IdEntidad];
    ALTER TABLE [Boveda].[MovimientoBovedaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[NovedadCajero]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[NovedadCajero] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.NovedadCajero tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[NovedadCajero] DROP CONSTRAINT IF EXISTS [DF_NovedadCajero_IdEntidad];
    ALTER TABLE [Boveda].[NovedadCajero] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBoveda]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[SolicitudMovimientoBoveda] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.SolicitudMovimientoBoveda tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[SolicitudMovimientoBoveda] DROP CONSTRAINT IF EXISTS [DF_SolicitudMovimientoBoveda_IdEntidad];
    ALTER TABLE [Boveda].[SolicitudMovimientoBoveda] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBovedaConteo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[SolicitudMovimientoBovedaConteo] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.SolicitudMovimientoBovedaConteo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaConteo] DROP CONSTRAINT IF EXISTS [DF_SolicitudMovimientoBovedaConteo_IdEntidad];
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaConteo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBovedaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Boveda].[SolicitudMovimientoBovedaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Boveda.SolicitudMovimientoBovedaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaDenominacion] DROP CONSTRAINT IF EXISTS [DF_SolicitudMovimientoBovedaDenominacion_IdEntidad];
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaDenominacion] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'ArqueoBoveda', N'Propia'),
    (N'ArqueoBovedaDenominacion', N'Propia'),
    (N'BilleteSerie', N'Propia'),
    (N'Boveda', N'Propia'),
    (N'BovedaDenominacion', N'Propia'),
    (N'CupoSolicitudMovimiento', N'Propia'),
    (N'MovimientoBoveda', N'Propia'),
    (N'MovimientoBovedaDenominacion', N'Propia'),
    (N'NovedadCajero', N'Propia'),
    (N'SolicitudMovimientoBoveda', N'Propia'),
    (N'SolicitudMovimientoBovedaConteo', N'Propia'),
    (N'SolicitudMovimientoBovedaDenominacion', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Boveda'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
