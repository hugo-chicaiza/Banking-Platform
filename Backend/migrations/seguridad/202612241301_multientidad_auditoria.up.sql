/* Multientidad, fase 1: SeguridadDB, esquema Auditoria. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Auditoria].[Alerta]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.Alerta.', 1;
IF COL_LENGTH(N'[Auditoria].[Alerta]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[Alerta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Alerta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[AlertaEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.AlertaEvento.', 1;
IF COL_LENGTH(N'[Auditoria].[AlertaEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[AlertaEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AlertaEvento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[Auditoria]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.Auditoria.', 1;
IF COL_LENGTH(N'[Auditoria].[Auditoria]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[Auditoria] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Auditoria_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[AuditoriaArchivo]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.AuditoriaArchivo.', 1;
IF COL_LENGTH(N'[Auditoria].[AuditoriaArchivo]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[AuditoriaArchivo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AuditoriaArchivo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[EventoDetalle]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.EventoDetalle.', 1;
IF COL_LENGTH(N'[Auditoria].[EventoDetalle]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[EventoDetalle] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_EventoDetalle_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[EventoDetalleArchivo]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.EventoDetalleArchivo.', 1;
IF COL_LENGTH(N'[Auditoria].[EventoDetalleArchivo]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[EventoDetalleArchivo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_EventoDetalleArchivo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[EventoPendiente]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.EventoPendiente.', 1;
IF COL_LENGTH(N'[Auditoria].[EventoPendiente]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[EventoPendiente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_EventoPendiente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[ReglaAlerta]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.ReglaAlerta.', 1;
IF COL_LENGTH(N'[Auditoria].[ReglaAlerta]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[ReglaAlerta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ReglaAlerta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Auditoria].[VerificacionIntegridad]', N'U') IS NULL THROW 57950, N'Falta la tabla Auditoria.VerificacionIntegridad.', 1;
IF COL_LENGTH(N'[Auditoria].[VerificacionIntegridad]', N'IdEntidad') IS NULL
    ALTER TABLE [Auditoria].[VerificacionIntegridad] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_VerificacionIntegridad_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'Alerta', N'Propia'),
    (N'AlertaEvento', N'Propia'),
    (N'Auditoria', N'Propia'),
    (N'AuditoriaArchivo', N'Propia'),
    (N'EventoDetalle', N'Propia'),
    (N'EventoDetalleArchivo', N'Propia'),
    (N'EventoPendiente', N'Propia'),
    (N'ReglaAlerta', N'Propia'),
    (N'TipoEvento', N'Com' + NCHAR(250) + N'n'),
    (N'VerificacionIntegridad', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Auditoria'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Auditoria sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
