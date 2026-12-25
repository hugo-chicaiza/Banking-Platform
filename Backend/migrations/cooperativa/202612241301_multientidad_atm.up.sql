/* Multientidad, fase 1: CooperativaDB, esquema ATM. Grupo de cada tabla (propiedad extendida
   'multientidad') e IdEntidad en las propias. Repetible. ADD NOT NULL con DEFAULT no hace
   UPDATE: no dispara los disparadores. Reversion: .down.sql. */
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
IF OBJECT_ID(N'[ATM].[ATM]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.ATM.', 1;
IF COL_LENGTH(N'[ATM].[ATM]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[ATM] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ATM_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[CuadreATM]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.CuadreATM.', 1;
IF COL_LENGTH(N'[ATM].[CuadreATM]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[CuadreATM] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuadreATM_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[Gaveta]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.Gaveta.', 1;
IF COL_LENGTH(N'[ATM].[Gaveta]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[Gaveta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Gaveta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[GavetaMovimiento]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.GavetaMovimiento.', 1;
IF COL_LENGTH(N'[ATM].[GavetaMovimiento]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[GavetaMovimiento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_GavetaMovimiento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[LiquidacionRed]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.LiquidacionRed.', 1;
IF COL_LENGTH(N'[ATM].[LiquidacionRed]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[LiquidacionRed] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_LiquidacionRed_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[PartidaRed]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.PartidaRed.', 1;
IF COL_LENGTH(N'[ATM].[PartidaRed]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[PartidaRed] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PartidaRed_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ATM].[SolicitudEfectivoATM]', N'U') IS NULL THROW 57950, N'Falta la tabla ATM.SolicitudEfectivoATM.', 1;
IF COL_LENGTH(N'[ATM].[SolicitudEfectivoATM]', N'IdEntidad') IS NULL
    ALTER TABLE [ATM].[SolicitudEfectivoATM] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudEfectivoATM_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''ATM'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[ATM].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de ATM sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
