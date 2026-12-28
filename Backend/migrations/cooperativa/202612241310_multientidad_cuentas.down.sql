/* Reversion de multientidad, fase 1: CooperativaDB, esquema Cuentas. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Cuentas].[AsignacionRedencion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[AsignacionRedencion] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.AsignacionRedencion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[AsignacionRedencion] DROP CONSTRAINT IF EXISTS [DF_AsignacionRedencion_IdEntidad];
    ALTER TABLE [Cuentas].[AsignacionRedencion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[Cuenta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[Cuenta] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.Cuenta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[Cuenta] DROP CONSTRAINT IF EXISTS [DF_Cuenta_IdEntidad];
    ALTER TABLE [Cuentas].[Cuenta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[CuentaAutorizado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[CuentaAutorizado] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.CuentaAutorizado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[CuentaAutorizado] DROP CONSTRAINT IF EXISTS [DF_CuentaAutorizado_IdEntidad];
    ALTER TABLE [Cuentas].[CuentaAutorizado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[CuentaEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[CuentaEvento] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.CuentaEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[CuentaEvento] DROP CONSTRAINT IF EXISTS [DF_CuentaEvento_IdEntidad];
    ALTER TABLE [Cuentas].[CuentaEvento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[InteresCapitalizacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[InteresCapitalizacion] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.InteresCapitalizacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[InteresCapitalizacion] DROP CONSTRAINT IF EXISTS [DF_InteresCapitalizacion_IdEntidad];
    ALTER TABLE [Cuentas].[InteresCapitalizacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[InteresCapitalizacionDetalle]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[InteresCapitalizacionDetalle] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.InteresCapitalizacionDetalle tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[InteresCapitalizacionDetalle] DROP CONSTRAINT IF EXISTS [DF_InteresCapitalizacionDetalle_IdEntidad];
    ALTER TABLE [Cuentas].[InteresCapitalizacionDetalle] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[InteresDevengado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[InteresDevengado] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.InteresDevengado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[InteresDevengado] DROP CONSTRAINT IF EXISTS [DF_InteresDevengado_IdEntidad];
    ALTER TABLE [Cuentas].[InteresDevengado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[InteresDia]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[InteresDia] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.InteresDia tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[InteresDia] DROP CONSTRAINT IF EXISTS [DF_InteresDia_IdEntidad];
    ALTER TABLE [Cuentas].[InteresDia] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[MovimientoTransaccion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[MovimientoTransaccion] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.MovimientoTransaccion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[MovimientoTransaccion] DROP CONSTRAINT IF EXISTS [DF_MovimientoTransaccion_IdEntidad];
    ALTER TABLE [Cuentas].[MovimientoTransaccion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[PagoJudicial]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[PagoJudicial] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.PagoJudicial tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[PagoJudicial] DROP CONSTRAINT IF EXISTS [DF_PagoJudicial_IdEntidad];
    ALTER TABLE [Cuentas].[PagoJudicial] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[PagoRedencion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[PagoRedencion] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.PagoRedencion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[PagoRedencion] DROP CONSTRAINT IF EXISTS [DF_PagoRedencion_IdEntidad];
    ALTER TABLE [Cuentas].[PagoRedencion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[RedencionAportes]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[RedencionAportes] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.RedencionAportes tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[RedencionAportes] DROP CONSTRAINT IF EXISTS [DF_RedencionAportes_IdEntidad];
    ALTER TABLE [Cuentas].[RedencionAportes] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Cuentas].[Retencion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Cuentas].[Retencion] WHERE IdEntidad <> 1) THROW 57952, N''Cuentas.Retencion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Cuentas].[Retencion] DROP CONSTRAINT IF EXISTS [DF_Retencion_IdEntidad];
    ALTER TABLE [Cuentas].[Retencion] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'AsignacionRedencion', N'Propia'),
    (N'Cuenta', N'Propia'),
    (N'CuentaAutorizado', N'Propia'),
    (N'CuentaEvento', N'Propia'),
    (N'InteresCapitalizacion', N'Propia'),
    (N'InteresCapitalizacionDetalle', N'Propia'),
    (N'InteresDevengado', N'Propia'),
    (N'InteresDia', N'Propia'),
    (N'MovimientoTransaccion', N'Propia'),
    (N'PagoJudicial', N'Propia'),
    (N'PagoRedencion', N'Propia'),
    (N'RedencionAportes', N'Propia'),
    (N'Retencion', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Cuentas'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
