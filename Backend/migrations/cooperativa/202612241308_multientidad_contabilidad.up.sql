/* Multientidad, fase 1: CooperativaDB, esquema Contabilidad. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Contabilidad].[AprobacionEstados]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.AprobacionEstados.', 1;
IF COL_LENGTH(N'[Contabilidad].[AprobacionEstados]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[AprobacionEstados] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AprobacionEstados_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[AsientoContable]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.AsientoContable.', 1;
IF COL_LENGTH(N'[Contabilidad].[AsientoContable]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[AsientoContable] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AsientoContable_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[AsientoDocumentoSoporte]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.AsientoDocumentoSoporte.', 1;
IF COL_LENGTH(N'[Contabilidad].[AsientoDocumentoSoporte]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[AsientoDocumentoSoporte] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AsientoDocumentoSoporte_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[AsientoManualAnulacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.AsientoManualAnulacion.', 1;
IF COL_LENGTH(N'[Contabilidad].[AsientoManualAnulacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[AsientoManualAnulacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AsientoManualAnulacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[AsientoManualLinea]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.AsientoManualLinea.', 1;
IF COL_LENGTH(N'[Contabilidad].[AsientoManualLinea]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[AsientoManualLinea] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AsientoManualLinea_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[CierreDiario]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.CierreDiario.', 1;
IF COL_LENGTH(N'[Contabilidad].[CierreDiario]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[CierreDiario] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CierreDiario_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[ClaseCuentaProducto]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.ClaseCuentaProducto.', 1;
IF COL_LENGTH(N'[Contabilidad].[ClaseCuentaProducto]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[ClaseCuentaProducto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClaseCuentaProducto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[ConceptoContable]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.ConceptoContable.', 1;
IF COL_LENGTH(N'[Contabilidad].[ConceptoContable]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[ConceptoContable] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ConceptoContable_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[CuentaProducto]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.CuentaProducto.', 1;
IF COL_LENGTH(N'[Contabilidad].[CuentaProducto]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[CuentaProducto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuentaProducto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[CuentasContables]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.CuentasContables.', 1;
IF COL_LENGTH(N'[Contabilidad].[CuentasContables]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[CuentasContables] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuentasContables_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[FechaContable]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.FechaContable.', 1;
IF COL_LENGTH(N'[Contabilidad].[FechaContable]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[FechaContable] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_FechaContable_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[Feriado]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.Feriado.', 1;
IF COL_LENGTH(N'[Contabilidad].[Feriado]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[Feriado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Feriado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[ImportacionCatalogo]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.ImportacionCatalogo.', 1;
IF COL_LENGTH(N'[Contabilidad].[ImportacionCatalogo]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[ImportacionCatalogo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ImportacionCatalogo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[MovimientosContables]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.MovimientosContables.', 1;
IF COL_LENGTH(N'[Contabilidad].[MovimientosContables]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[MovimientosContables] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientosContables_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[PeriodoContable]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.PeriodoContable.', 1;
IF COL_LENGTH(N'[Contabilidad].[PeriodoContable]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[PeriodoContable] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PeriodoContable_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[PlantillaAsiento]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.PlantillaAsiento.', 1;
IF COL_LENGTH(N'[Contabilidad].[PlantillaAsiento]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[PlantillaAsiento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PlantillaAsiento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[PlantillaAsientoDetalle]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.PlantillaAsientoDetalle.', 1;
IF COL_LENGTH(N'[Contabilidad].[PlantillaAsientoDetalle]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[PlantillaAsientoDetalle] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PlantillaAsientoDetalle_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Contabilidad].[PlantillaBoveda]', N'U') IS NULL THROW 57950, N'Falta la tabla Contabilidad.PlantillaBoveda.', 1;
IF COL_LENGTH(N'[Contabilidad].[PlantillaBoveda]', N'IdEntidad') IS NULL
    ALTER TABLE [Contabilidad].[PlantillaBoveda] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PlantillaBoveda_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'AprobacionEstados', N'Propia'),
    (N'AsientoContable', N'Propia'),
    (N'AsientoDocumentoSoporte', N'Propia'),
    (N'AsientoManualAnulacion', N'Propia'),
    (N'AsientoManualLinea', N'Propia'),
    (N'CierreDiario', N'Propia'),
    (N'ClaseCuentaProducto', N'Propia'),
    (N'ConceptoContable', N'Propia'),
    (N'CuentaProducto', N'Propia'),
    (N'CuentasContables', N'Propia'),
    (N'ElementoCUC', N'Com' + NCHAR(250) + N'n'),
    (N'FechaContable', N'Propia'),
    (N'Feriado', N'Propia'),
    (N'ImportacionCatalogo', N'Propia'),
    (N'MovimientosContables', N'Propia'),
    (N'PeriodoContable', N'Propia'),
    (N'PlantillaAsiento', N'Propia'),
    (N'PlantillaAsientoDetalle', N'Propia'),
    (N'PlantillaBoveda', N'Propia'),
    (N'RolCuentaProducto', N'Com' + NCHAR(250) + N'n'),
    (N'TiposAsiento', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Contabilidad'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Contabilidad sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
