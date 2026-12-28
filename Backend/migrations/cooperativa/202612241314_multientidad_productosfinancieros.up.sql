/* Multientidad, fase 1: CooperativaDB, esquema ProductosFinancieros. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[ProductosFinancieros].[GrupoProducto]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.GrupoProducto.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[GrupoProducto]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[GrupoProducto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_GrupoProducto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[Producto]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.Producto.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[Producto]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[Producto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Producto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoCanalCupo]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoCanalCupo.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoCanalCupo]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoCanalCupo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoCanalCupo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoComision]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoComision.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoComision]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoComision] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoComision_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoRestriccion]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoRestriccion.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoRestriccion]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoRestriccion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoRestriccion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoSeguro]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoSeguro.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoSeguro]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoSeguro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoSeguro_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoSistemaAmortizacion]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoSistemaAmortizacion.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoSistemaAmortizacion]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoSistemaAmortizacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoSistemaAmortizacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ProductoTasaInteres]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ProductoTasaInteres.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ProductoTasaInteres]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ProductoTasaInteres] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ProductoTasaInteres_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[Red]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.Red.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[Red]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[Red] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Red_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[ReglaNumeracion]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.ReglaNumeracion.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[ReglaNumeracion]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[ReglaNumeracion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ReglaNumeracion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[SecuenciaCuenta]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.SecuenciaCuenta.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[SecuenciaCuenta]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[SecuenciaCuenta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SecuenciaCuenta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[SubProducto]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.SubProducto.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[SubProducto]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[SubProducto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SubProducto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[ProductosFinancieros].[SubProductoCondicion]', N'U') IS NULL THROW 57950, N'Falta la tabla ProductosFinancieros.SubProductoCondicion.', 1;
IF COL_LENGTH(N'[ProductosFinancieros].[SubProductoCondicion]', N'IdEntidad') IS NULL
    ALTER TABLE [ProductosFinancieros].[SubProductoCondicion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SubProductoCondicion_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''ProductosFinancieros'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[ProductosFinancieros].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de ProductosFinancieros sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
