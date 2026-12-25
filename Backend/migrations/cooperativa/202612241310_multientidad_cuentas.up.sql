/* Multientidad, fase 1: CooperativaDB, esquema Cuentas. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Cuentas].[AsignacionRedencion]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.AsignacionRedencion.', 1;
IF COL_LENGTH(N'[Cuentas].[AsignacionRedencion]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[AsignacionRedencion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AsignacionRedencion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[Cuenta]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.Cuenta.', 1;
IF COL_LENGTH(N'[Cuentas].[Cuenta]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[Cuenta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Cuenta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[CuentaAutorizado]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.CuentaAutorizado.', 1;
IF COL_LENGTH(N'[Cuentas].[CuentaAutorizado]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[CuentaAutorizado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuentaAutorizado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[CuentaEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.CuentaEvento.', 1;
IF COL_LENGTH(N'[Cuentas].[CuentaEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[CuentaEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuentaEvento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[InteresCapitalizacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.InteresCapitalizacion.', 1;
IF COL_LENGTH(N'[Cuentas].[InteresCapitalizacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[InteresCapitalizacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InteresCapitalizacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[InteresCapitalizacionDetalle]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.InteresCapitalizacionDetalle.', 1;
IF COL_LENGTH(N'[Cuentas].[InteresCapitalizacionDetalle]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[InteresCapitalizacionDetalle] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InteresCapitalizacionDetalle_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[InteresDevengado]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.InteresDevengado.', 1;
IF COL_LENGTH(N'[Cuentas].[InteresDevengado]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[InteresDevengado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InteresDevengado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[InteresDia]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.InteresDia.', 1;
IF COL_LENGTH(N'[Cuentas].[InteresDia]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[InteresDia] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InteresDia_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[MovimientoTransaccion]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.MovimientoTransaccion.', 1;
IF COL_LENGTH(N'[Cuentas].[MovimientoTransaccion]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[MovimientoTransaccion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_MovimientoTransaccion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[PagoJudicial]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.PagoJudicial.', 1;
IF COL_LENGTH(N'[Cuentas].[PagoJudicial]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[PagoJudicial] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PagoJudicial_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[PagoRedencion]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.PagoRedencion.', 1;
IF COL_LENGTH(N'[Cuentas].[PagoRedencion]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[PagoRedencion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PagoRedencion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[RedencionAportes]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.RedencionAportes.', 1;
IF COL_LENGTH(N'[Cuentas].[RedencionAportes]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[RedencionAportes] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RedencionAportes_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Cuentas].[Retencion]', N'U') IS NULL THROW 57950, N'Falta la tabla Cuentas.Retencion.', 1;
IF COL_LENGTH(N'[Cuentas].[Retencion]', N'IdEntidad') IS NULL
    ALTER TABLE [Cuentas].[Retencion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Retencion_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Cuentas'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Cuentas].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Cuentas sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
