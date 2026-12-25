/* Multientidad, fase 1: SeguridadDB, esquema Tarjetas. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Tarjetas].[CambioPINATMOperacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjetas.CambioPINATMOperacion.', 1;
IF COL_LENGTH(N'[Tarjetas].[CambioPINATMOperacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjetas].[CambioPINATMOperacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CambioPINATMOperacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjetas].[TarjetaDatosSeguros]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjetas.TarjetaDatosSeguros.', 1;
IF COL_LENGTH(N'[Tarjetas].[TarjetaDatosSeguros]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjetas].[TarjetaDatosSeguros] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TarjetaDatosSeguros_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjetas].[TarjetaNumeroCifrado]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjetas.TarjetaNumeroCifrado.', 1;
IF COL_LENGTH(N'[Tarjetas].[TarjetaNumeroCifrado]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjetas].[TarjetaNumeroCifrado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TarjetaNumeroCifrado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjetas].[TarjetaPIN]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjetas.TarjetaPIN.', 1;
IF COL_LENGTH(N'[Tarjetas].[TarjetaPIN]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjetas].[TarjetaPIN] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TarjetaPIN_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'CambioPINATMOperacion', N'Propia'),
    (N'TarjetaDatosSeguros', N'Propia'),
    (N'TarjetaNumeroCifrado', N'Propia'),
    (N'TarjetaPIN', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Tarjetas'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Tarjetas].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Tarjetas sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
