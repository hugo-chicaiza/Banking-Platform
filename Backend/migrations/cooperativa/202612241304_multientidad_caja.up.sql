/* Multientidad, fase 1: CooperativaDB, esquema Caja. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Caja].[CajaFisica]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.CajaFisica.', 1;
IF COL_LENGTH(N'[Caja].[CajaFisica]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[CajaFisica] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CajaFisica_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[CajerosAsignadosAgencia]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.CajerosAsignadosAgencia.', 1;
IF COL_LENGTH(N'[Caja].[CajerosAsignadosAgencia]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[CajerosAsignadosAgencia] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CajerosAsignadosAgencia_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[CuadreCaja]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.CuadreCaja.', 1;
IF COL_LENGTH(N'[Caja].[CuadreCaja]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[CuadreCaja] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuadreCaja_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[DevolucionCajaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.DevolucionCajaDenominacion.', 1;
IF COL_LENGTH(N'[Caja].[DevolucionCajaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[DevolucionCajaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_DevolucionCajaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[DevolucionesCaja]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.DevolucionesCaja.', 1;
IF COL_LENGTH(N'[Caja].[DevolucionesCaja]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[DevolucionesCaja] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_DevolucionesCaja_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[DotacionCajaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.DotacionCajaDenominacion.', 1;
IF COL_LENGTH(N'[Caja].[DotacionCajaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[DotacionCajaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_DotacionCajaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[DotacionesCaja]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.DotacionesCaja.', 1;
IF COL_LENGTH(N'[Caja].[DotacionesCaja]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[DotacionesCaja] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_DotacionesCaja_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[InventarioJornada]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.InventarioJornada.', 1;
IF COL_LENGTH(N'[Caja].[InventarioJornada]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[InventarioJornada] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InventarioJornada_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[JornadasCaja]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.JornadasCaja.', 1;
IF COL_LENGTH(N'[Caja].[JornadasCaja]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[JornadasCaja] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_JornadasCaja_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[MovimientoCajaDenominacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.MovimientoCajaDenominacion.', 1;
IF COL_LENGTH(N'[Caja].[MovimientoCajaDenominacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[MovimientoCajaDenominacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientoCajaDenominacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[MovimientosCaja]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.MovimientosCaja.', 1;
IF COL_LENGTH(N'[Caja].[MovimientosCaja]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[MovimientosCaja] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientosCaja_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[SolicitudDevolucion]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.SolicitudDevolucion.', 1;
IF COL_LENGTH(N'[Caja].[SolicitudDevolucion]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[SolicitudDevolucion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudDevolucion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Caja].[SolicitudDotacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Caja.SolicitudDotacion.', 1;
IF COL_LENGTH(N'[Caja].[SolicitudDotacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Caja].[SolicitudDotacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudDotacion_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Caja'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Caja].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Caja sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
