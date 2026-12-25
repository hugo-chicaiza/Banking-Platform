/* Reversion de multientidad, fase 1: CooperativaDB, esquema ProductosFinancieros. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[ProductosFinancieros].[GrupoProducto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[GrupoProducto] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.GrupoProducto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[GrupoProducto] DROP CONSTRAINT IF EXISTS [DF_GrupoProducto_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[GrupoProducto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[Producto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[Producto] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.Producto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[Producto] DROP CONSTRAINT IF EXISTS [DF_Producto_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[Producto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoCanalCupo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoCanalCupo] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoCanalCupo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoCanalCupo] DROP CONSTRAINT IF EXISTS [DF_ProductoCanalCupo_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoCanalCupo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoComision]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoComision] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoComision tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoComision] DROP CONSTRAINT IF EXISTS [DF_ProductoComision_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoComision] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoRestriccion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoRestriccion] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoRestriccion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoRestriccion] DROP CONSTRAINT IF EXISTS [DF_ProductoRestriccion_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoRestriccion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoSeguro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoSeguro] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoSeguro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoSeguro] DROP CONSTRAINT IF EXISTS [DF_ProductoSeguro_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoSeguro] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoSistemaAmortizacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoSistemaAmortizacion] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoSistemaAmortizacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoSistemaAmortizacion] DROP CONSTRAINT IF EXISTS [DF_ProductoSistemaAmortizacion_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoSistemaAmortizacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoTasaInteres]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ProductoTasaInteres] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ProductoTasaInteres tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ProductoTasaInteres] DROP CONSTRAINT IF EXISTS [DF_ProductoTasaInteres_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ProductoTasaInteres] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[Red]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[Red] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.Red tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[Red] DROP CONSTRAINT IF EXISTS [DF_Red_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[Red] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[ReglaNumeracion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[ReglaNumeracion] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.ReglaNumeracion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[ReglaNumeracion] DROP CONSTRAINT IF EXISTS [DF_ReglaNumeracion_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[ReglaNumeracion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[SecuenciaCuenta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[SecuenciaCuenta] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.SecuenciaCuenta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[SecuenciaCuenta] DROP CONSTRAINT IF EXISTS [DF_SecuenciaCuenta_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[SecuenciaCuenta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[SubProducto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[SubProducto] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.SubProducto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[SubProducto] DROP CONSTRAINT IF EXISTS [DF_SubProducto_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[SubProducto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[ProductosFinancieros].[SubProductoCondicion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [ProductosFinancieros].[SubProductoCondicion] WHERE IdEntidad <> 1) THROW 57952, N''ProductosFinancieros.SubProductoCondicion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [ProductosFinancieros].[SubProductoCondicion] DROP CONSTRAINT IF EXISTS [DF_SubProductoCondicion_IdEntidad];
    ALTER TABLE [ProductosFinancieros].[SubProductoCondicion] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'GrupoProducto', N'Propia'),
    (N'Producto', N'Propia'),
    (N'ProductoCanalCupo', N'Propia'),
    (N'ProductoComision', N'Propia'),
    (N'ProductoRestriccion', N'Propia'),
    (N'ProductoSeguro', N'Propia'),
    (N'ProductoSistemaAmortizacion', N'Propia'),
    (N'ProductoTasaInteres', N'Propia'),
    (N'Red', N'Propia'),
    (N'ReglaNumeracion', N'Propia'),
    (N'SecuenciaCuenta', N'Propia'),
    (N'SubProducto', N'Propia'),
    (N'SubProductoCondicion', N'Propia'),
    (N'TipoProducto', N'Com' + NCHAR(250) + N'n'),
    (N'TipoRestriccion', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''ProductosFinancieros'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
