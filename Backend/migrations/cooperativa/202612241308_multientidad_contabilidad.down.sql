/* Reversion de multientidad, fase 1: CooperativaDB, esquema Contabilidad. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Contabilidad].[AprobacionEstados]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[AprobacionEstados] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.AprobacionEstados tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[AprobacionEstados] DROP CONSTRAINT IF EXISTS [DF_AprobacionEstados_IdEntidad];
    ALTER TABLE [Contabilidad].[AprobacionEstados] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[AsientoContable]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[AsientoContable] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.AsientoContable tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[AsientoContable] DROP CONSTRAINT IF EXISTS [DF_AsientoContable_IdEntidad];
    ALTER TABLE [Contabilidad].[AsientoContable] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[AsientoDocumentoSoporte]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[AsientoDocumentoSoporte] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.AsientoDocumentoSoporte tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[AsientoDocumentoSoporte] DROP CONSTRAINT IF EXISTS [DF_AsientoDocumentoSoporte_IdEntidad];
    ALTER TABLE [Contabilidad].[AsientoDocumentoSoporte] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[AsientoManualAnulacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[AsientoManualAnulacion] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.AsientoManualAnulacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[AsientoManualAnulacion] DROP CONSTRAINT IF EXISTS [DF_AsientoManualAnulacion_IdEntidad];
    ALTER TABLE [Contabilidad].[AsientoManualAnulacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[AsientoManualLinea]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[AsientoManualLinea] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.AsientoManualLinea tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[AsientoManualLinea] DROP CONSTRAINT IF EXISTS [DF_AsientoManualLinea_IdEntidad];
    ALTER TABLE [Contabilidad].[AsientoManualLinea] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[CierreDiario]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[CierreDiario] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.CierreDiario tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[CierreDiario] DROP CONSTRAINT IF EXISTS [DF_CierreDiario_IdEntidad];
    ALTER TABLE [Contabilidad].[CierreDiario] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[ClaseCuentaProducto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[ClaseCuentaProducto] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.ClaseCuentaProducto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[ClaseCuentaProducto] DROP CONSTRAINT IF EXISTS [DF_ClaseCuentaProducto_IdEntidad];
    ALTER TABLE [Contabilidad].[ClaseCuentaProducto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[ConceptoContable]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[ConceptoContable] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.ConceptoContable tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[ConceptoContable] DROP CONSTRAINT IF EXISTS [DF_ConceptoContable_IdEntidad];
    ALTER TABLE [Contabilidad].[ConceptoContable] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[CuentaProducto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[CuentaProducto] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.CuentaProducto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[CuentaProducto] DROP CONSTRAINT IF EXISTS [DF_CuentaProducto_IdEntidad];
    ALTER TABLE [Contabilidad].[CuentaProducto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[CuentasContables]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[CuentasContables] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.CuentasContables tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[CuentasContables] DROP CONSTRAINT IF EXISTS [DF_CuentasContables_IdEntidad];
    ALTER TABLE [Contabilidad].[CuentasContables] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[FechaContable]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[FechaContable] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.FechaContable tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[FechaContable] DROP CONSTRAINT IF EXISTS [DF_FechaContable_IdEntidad];
    ALTER TABLE [Contabilidad].[FechaContable] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[Feriado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[Feriado] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.Feriado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[Feriado] DROP CONSTRAINT IF EXISTS [DF_Feriado_IdEntidad];
    ALTER TABLE [Contabilidad].[Feriado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[ImportacionCatalogo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[ImportacionCatalogo] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.ImportacionCatalogo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[ImportacionCatalogo] DROP CONSTRAINT IF EXISTS [DF_ImportacionCatalogo_IdEntidad];
    ALTER TABLE [Contabilidad].[ImportacionCatalogo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[MovimientosContables]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[MovimientosContables] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.MovimientosContables tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[MovimientosContables] DROP CONSTRAINT IF EXISTS [DF_MovimientosContables_IdEntidad];
    ALTER TABLE [Contabilidad].[MovimientosContables] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[PeriodoContable]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[PeriodoContable] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.PeriodoContable tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[PeriodoContable] DROP CONSTRAINT IF EXISTS [DF_PeriodoContable_IdEntidad];
    ALTER TABLE [Contabilidad].[PeriodoContable] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[PlantillaAsiento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[PlantillaAsiento] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.PlantillaAsiento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[PlantillaAsiento] DROP CONSTRAINT IF EXISTS [DF_PlantillaAsiento_IdEntidad];
    ALTER TABLE [Contabilidad].[PlantillaAsiento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[PlantillaAsientoDetalle]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[PlantillaAsientoDetalle] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.PlantillaAsientoDetalle tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[PlantillaAsientoDetalle] DROP CONSTRAINT IF EXISTS [DF_PlantillaAsientoDetalle_IdEntidad];
    ALTER TABLE [Contabilidad].[PlantillaAsientoDetalle] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Contabilidad].[PlantillaBoveda]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Contabilidad].[PlantillaBoveda] WHERE IdEntidad <> 1) THROW 57952, N''Contabilidad.PlantillaBoveda tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Contabilidad].[PlantillaBoveda] DROP CONSTRAINT IF EXISTS [DF_PlantillaBoveda_IdEntidad];
    ALTER TABLE [Contabilidad].[PlantillaBoveda] DROP COLUMN IdEntidad;
END;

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Contabilidad'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Contabilidad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
