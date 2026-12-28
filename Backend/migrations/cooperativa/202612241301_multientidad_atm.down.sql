/* Reversion de multientidad, fase 1: CooperativaDB, esquema ATM. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[ATM].[ATM]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[ATM] WHERE IdEntidad <> 1) THROW 57952, N''ATM.ATM tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[ATM] DROP CONSTRAINT IF EXISTS [DF_ATM_IdEntidad];
    ALTER TABLE [ATM].[ATM] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[CuadreATM]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[CuadreATM] WHERE IdEntidad <> 1) THROW 57952, N''ATM.CuadreATM tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[CuadreATM] DROP CONSTRAINT IF EXISTS [DF_CuadreATM_IdEntidad];
    ALTER TABLE [ATM].[CuadreATM] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[Gaveta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[Gaveta] WHERE IdEntidad <> 1) THROW 57952, N''ATM.Gaveta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[Gaveta] DROP CONSTRAINT IF EXISTS [DF_Gaveta_IdEntidad];
    ALTER TABLE [ATM].[Gaveta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[GavetaMovimiento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[GavetaMovimiento] WHERE IdEntidad <> 1) THROW 57952, N''ATM.GavetaMovimiento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[GavetaMovimiento] DROP CONSTRAINT IF EXISTS [DF_GavetaMovimiento_IdEntidad];
    ALTER TABLE [ATM].[GavetaMovimiento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[LiquidacionRed]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[LiquidacionRed] WHERE IdEntidad <> 1) THROW 57952, N''ATM.LiquidacionRed tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[LiquidacionRed] DROP CONSTRAINT IF EXISTS [DF_LiquidacionRed_IdEntidad];
    ALTER TABLE [ATM].[LiquidacionRed] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[PartidaRed]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[PartidaRed] WHERE IdEntidad <> 1) THROW 57952, N''ATM.PartidaRed tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[PartidaRed] DROP CONSTRAINT IF EXISTS [DF_PartidaRed_IdEntidad];
    ALTER TABLE [ATM].[PartidaRed] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ATM].[SolicitudEfectivoATM]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ATM].[SolicitudEfectivoATM] WHERE IdEntidad <> 1) THROW 57952, N''ATM.SolicitudEfectivoATM tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ATM].[SolicitudEfectivoATM] DROP CONSTRAINT IF EXISTS [DF_SolicitudEfectivoATM_IdEntidad];
    ALTER TABLE [ATM].[SolicitudEfectivoATM] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'ATM', N'Propia'),
    (N'CuadreATM', N'Propia'),
    (N'Gaveta', N'Propia'),
    (N'GavetaMovimiento', N'Propia'),
    (N'LiquidacionRed', N'Propia'),
    (N'PartidaRed', N'Propia'),
    (N'SolicitudEfectivoATM', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''ATM'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
