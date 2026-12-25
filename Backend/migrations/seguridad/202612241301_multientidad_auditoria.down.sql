/* Reversion de multientidad, fase 1: SeguridadDB, esquema Auditoria. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Auditoria].[Alerta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[Alerta] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.Alerta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[Alerta] DROP CONSTRAINT IF EXISTS [DF_Alerta_IdEntidad];
    ALTER TABLE [Auditoria].[Alerta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[AlertaEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[AlertaEvento] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.AlertaEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[AlertaEvento] DROP CONSTRAINT IF EXISTS [DF_AlertaEvento_IdEntidad];
    ALTER TABLE [Auditoria].[AlertaEvento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[Auditoria]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[Auditoria] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.Auditoria tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[Auditoria] DROP CONSTRAINT IF EXISTS [DF_Auditoria_IdEntidad];
    ALTER TABLE [Auditoria].[Auditoria] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[AuditoriaArchivo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[AuditoriaArchivo] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.AuditoriaArchivo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[AuditoriaArchivo] DROP CONSTRAINT IF EXISTS [DF_AuditoriaArchivo_IdEntidad];
    ALTER TABLE [Auditoria].[AuditoriaArchivo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[EventoDetalle]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[EventoDetalle] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.EventoDetalle tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[EventoDetalle] DROP CONSTRAINT IF EXISTS [DF_EventoDetalle_IdEntidad];
    ALTER TABLE [Auditoria].[EventoDetalle] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[EventoDetalleArchivo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[EventoDetalleArchivo] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.EventoDetalleArchivo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[EventoDetalleArchivo] DROP CONSTRAINT IF EXISTS [DF_EventoDetalleArchivo_IdEntidad];
    ALTER TABLE [Auditoria].[EventoDetalleArchivo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[EventoPendiente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[EventoPendiente] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.EventoPendiente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[EventoPendiente] DROP CONSTRAINT IF EXISTS [DF_EventoPendiente_IdEntidad];
    ALTER TABLE [Auditoria].[EventoPendiente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[ReglaAlerta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[ReglaAlerta] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.ReglaAlerta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[ReglaAlerta] DROP CONSTRAINT IF EXISTS [DF_ReglaAlerta_IdEntidad];
    ALTER TABLE [Auditoria].[ReglaAlerta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Auditoria].[VerificacionIntegridad]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Auditoria].[VerificacionIntegridad] WHERE IdEntidad <> 1) THROW 57952, N''Auditoria.VerificacionIntegridad tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Auditoria].[VerificacionIntegridad] DROP CONSTRAINT IF EXISTS [DF_VerificacionIntegridad_IdEntidad];
    ALTER TABLE [Auditoria].[VerificacionIntegridad] DROP COLUMN IdEntidad;
END;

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Auditoria'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Auditoria].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
