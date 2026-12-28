/* Multientidad, fase 1: CooperativaDB, esquema Tarjeta. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Tarjeta].[BIN]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.BIN.', 1;
IF COL_LENGTH(N'[Tarjeta].[BIN]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[BIN] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_BIN_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjeta].[CambioPINATMAplicado]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.CambioPINATMAplicado.', 1;
IF COL_LENGTH(N'[Tarjeta].[CambioPINATMAplicado]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[CambioPINATMAplicado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CambioPINATMAplicado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjeta].[EnviosTarjeta]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.EnviosTarjeta.', 1;
IF COL_LENGTH(N'[Tarjeta].[EnviosTarjeta]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[EnviosTarjeta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_EnviosTarjeta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjeta].[SolicitudAprobacionPendiente]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.SolicitudAprobacionPendiente.', 1;
IF COL_LENGTH(N'[Tarjeta].[SolicitudAprobacionPendiente]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[SolicitudAprobacionPendiente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudAprobacionPendiente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjeta].[Tarjeta]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.Tarjeta.', 1;
IF COL_LENGTH(N'[Tarjeta].[Tarjeta]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[Tarjeta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Tarjeta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Tarjeta].[TarjetaHis]', N'U') IS NULL THROW 57950, N'Falta la tabla Tarjeta.TarjetaHis.', 1;
IF COL_LENGTH(N'[Tarjeta].[TarjetaHis]', N'IdEntidad') IS NULL
    ALTER TABLE [Tarjeta].[TarjetaHis] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TarjetaHis_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'BIN', N'Propia'),
    (N'CambioPINATMAplicado', N'Propia'),
    (N'EnviosTarjeta', N'Propia'),
    (N'SolicitudAprobacionPendiente', N'Propia'),
    (N'Tarjeta', N'Propia'),
    (N'TarjetaHis', N'Propia'),
    (N'TransicionEstado', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Tarjeta'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Tarjeta].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Tarjeta sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
