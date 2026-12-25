/* Multientidad, fase 1: CooperativaDB, esquema Boveda. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Boveda].[ArqueoBoveda]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.ArqueoBoveda.', 1;
IF COL_LENGTH(N'[Boveda].[ArqueoBoveda]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[ArqueoBoveda] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ArqueoBoveda_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[ArqueoBovedaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.ArqueoBovedaDenominacion.', 1;
IF COL_LENGTH(N'[Boveda].[ArqueoBovedaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[ArqueoBovedaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ArqueoBovedaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[BilleteSerie]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.BilleteSerie.', 1;
IF COL_LENGTH(N'[Boveda].[BilleteSerie]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[BilleteSerie] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_BilleteSerie_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[Boveda]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.Boveda.', 1;
IF COL_LENGTH(N'[Boveda].[Boveda]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[Boveda] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Boveda_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[BovedaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.BovedaDenominacion.', 1;
IF COL_LENGTH(N'[Boveda].[BovedaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[BovedaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_BovedaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[CupoSolicitudMovimiento]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.CupoSolicitudMovimiento.', 1;
IF COL_LENGTH(N'[Boveda].[CupoSolicitudMovimiento]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[CupoSolicitudMovimiento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CupoSolicitudMovimiento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[MovimientoBoveda]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.MovimientoBoveda.', 1;
IF COL_LENGTH(N'[Boveda].[MovimientoBoveda]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[MovimientoBoveda] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientoBoveda_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[MovimientoBovedaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.MovimientoBovedaDenominacion.', 1;
IF COL_LENGTH(N'[Boveda].[MovimientoBovedaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[MovimientoBovedaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientoBovedaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[NovedadCajero]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.NovedadCajero.', 1;
IF COL_LENGTH(N'[Boveda].[NovedadCajero]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[NovedadCajero] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_NovedadCajero_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[SolicitudMovimientoBoveda]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.SolicitudMovimientoBoveda.', 1;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBoveda]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[SolicitudMovimientoBoveda] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudMovimientoBoveda_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[SolicitudMovimientoBovedaConteo]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.SolicitudMovimientoBovedaConteo.', 1;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBovedaConteo]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaConteo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudMovimientoBovedaConteo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Boveda].[SolicitudMovimientoBovedaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Boveda.SolicitudMovimientoBovedaDenominacion.', 1;
IF COL_LENGTH(N'[Boveda].[SolicitudMovimientoBovedaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Boveda].[SolicitudMovimientoBovedaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudMovimientoBovedaDenominacion_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Boveda'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Boveda].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Boveda sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
