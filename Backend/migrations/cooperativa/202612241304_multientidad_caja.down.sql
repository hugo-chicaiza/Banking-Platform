/* Reversion de multientidad, fase 1: CooperativaDB, esquema Caja. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Caja].[CajaFisica]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[CajaFisica] WHERE IdEntidad <> 1) THROW 57952, N''Caja.CajaFisica tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[CajaFisica] DROP CONSTRAINT IF EXISTS [DF_CajaFisica_IdEntidad];
    ALTER TABLE [Caja].[CajaFisica] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[CajerosAsignadosAgencia]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[CajerosAsignadosAgencia] WHERE IdEntidad <> 1) THROW 57952, N''Caja.CajerosAsignadosAgencia tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[CajerosAsignadosAgencia] DROP CONSTRAINT IF EXISTS [DF_CajerosAsignadosAgencia_IdEntidad];
    ALTER TABLE [Caja].[CajerosAsignadosAgencia] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[CuadreCaja]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[CuadreCaja] WHERE IdEntidad <> 1) THROW 57952, N''Caja.CuadreCaja tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[CuadreCaja] DROP CONSTRAINT IF EXISTS [DF_CuadreCaja_IdEntidad];
    ALTER TABLE [Caja].[CuadreCaja] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[DevolucionCajaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[DevolucionCajaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Caja.DevolucionCajaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[DevolucionCajaDenominacion] DROP CONSTRAINT IF EXISTS [DF_DevolucionCajaDenominacion_IdEntidad];
    ALTER TABLE [Caja].[DevolucionCajaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[DevolucionesCaja]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[DevolucionesCaja] WHERE IdEntidad <> 1) THROW 57952, N''Caja.DevolucionesCaja tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[DevolucionesCaja] DROP CONSTRAINT IF EXISTS [DF_DevolucionesCaja_IdEntidad];
    ALTER TABLE [Caja].[DevolucionesCaja] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[DotacionCajaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[DotacionCajaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Caja.DotacionCajaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[DotacionCajaDenominacion] DROP CONSTRAINT IF EXISTS [DF_DotacionCajaDenominacion_IdEntidad];
    ALTER TABLE [Caja].[DotacionCajaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[DotacionesCaja]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[DotacionesCaja] WHERE IdEntidad <> 1) THROW 57952, N''Caja.DotacionesCaja tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[DotacionesCaja] DROP CONSTRAINT IF EXISTS [DF_DotacionesCaja_IdEntidad];
    ALTER TABLE [Caja].[DotacionesCaja] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[InventarioJornada]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[InventarioJornada] WHERE IdEntidad <> 1) THROW 57952, N''Caja.InventarioJornada tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[InventarioJornada] DROP CONSTRAINT IF EXISTS [DF_InventarioJornada_IdEntidad];
    ALTER TABLE [Caja].[InventarioJornada] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[JornadasCaja]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[JornadasCaja] WHERE IdEntidad <> 1) THROW 57952, N''Caja.JornadasCaja tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[JornadasCaja] DROP CONSTRAINT IF EXISTS [DF_JornadasCaja_IdEntidad];
    ALTER TABLE [Caja].[JornadasCaja] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[MovimientoCajaDenominacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[MovimientoCajaDenominacion] WHERE IdEntidad <> 1) THROW 57952, N''Caja.MovimientoCajaDenominacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[MovimientoCajaDenominacion] DROP CONSTRAINT IF EXISTS [DF_MovimientoCajaDenominacion_IdEntidad];
    ALTER TABLE [Caja].[MovimientoCajaDenominacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[MovimientosCaja]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[MovimientosCaja] WHERE IdEntidad <> 1) THROW 57952, N''Caja.MovimientosCaja tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[MovimientosCaja] DROP CONSTRAINT IF EXISTS [DF_MovimientosCaja_IdEntidad];
    ALTER TABLE [Caja].[MovimientosCaja] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[SolicitudDevolucion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[SolicitudDevolucion] WHERE IdEntidad <> 1) THROW 57952, N''Caja.SolicitudDevolucion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[SolicitudDevolucion] DROP CONSTRAINT IF EXISTS [DF_SolicitudDevolucion_IdEntidad];
    ALTER TABLE [Caja].[SolicitudDevolucion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Caja].[SolicitudDotacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Caja].[SolicitudDotacion] WHERE IdEntidad <> 1) THROW 57952, N''Caja.SolicitudDotacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Caja].[SolicitudDotacion] DROP CONSTRAINT IF EXISTS [DF_SolicitudDotacion_IdEntidad];
    ALTER TABLE [Caja].[SolicitudDotacion] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'CajaFisica', N'Propia'),
    (N'CajerosAsignadosAgencia', N'Propia'),
    (N'CuadreCaja', N'Propia'),
    (N'DevolucionCajaDenominacion', N'Propia'),
    (N'DevolucionesCaja', N'Propia'),
    (N'DotacionCajaDenominacion', N'Propia'),
    (N'DotacionesCaja', N'Propia'),
    (N'InventarioJornada', N'Propia'),
    (N'JornadasCaja', N'Propia'),
    (N'MovimientoCajaDenominacion', N'Propia'),
    (N'MovimientosCaja', N'Propia'),
    (N'SolicitudDevolucion', N'Propia'),
    (N'SolicitudDotacion', N'Propia'),
    (N'TipoMovimientoCaja', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Caja'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
