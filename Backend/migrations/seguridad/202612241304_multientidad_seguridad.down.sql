/* Reversion de multientidad, fase 1: SeguridadDB, esquema Seguridad. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Seguridad].[AccesoFuncionRol]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[AccesoFuncionRol] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.AccesoFuncionRol tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[AccesoFuncionRol] DROP CONSTRAINT IF EXISTS [DF_AccesoFuncionRol_IdEntidad];
    ALTER TABLE [Seguridad].[AccesoFuncionRol] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[AprobacionAplicada]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[AprobacionAplicada] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.AprobacionAplicada tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[AprobacionAplicada] DROP CONSTRAINT IF EXISTS [DF_AprobacionAplicada_IdEntidad];
    ALTER TABLE [Seguridad].[AprobacionAplicada] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[Bloqueos]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[Bloqueos] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.Bloqueos tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[Bloqueos] DROP CONSTRAINT IF EXISTS [DF_Bloqueos_IdEntidad];
    ALTER TABLE [Seguridad].[Bloqueos] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[ContextoAgenciaSesion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[ContextoAgenciaSesion] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.ContextoAgenciaSesion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[ContextoAgenciaSesion] DROP CONSTRAINT IF EXISTS [DF_ContextoAgenciaSesion_IdEntidad];
    ALTER TABLE [Seguridad].[ContextoAgenciaSesion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[InterbancariaCorrelacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[InterbancariaCorrelacion] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.InterbancariaCorrelacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[InterbancariaCorrelacion] DROP CONSTRAINT IF EXISTS [DF_InterbancariaCorrelacion_IdEntidad];
    ALTER TABLE [Seguridad].[InterbancariaCorrelacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[LogTransacciones]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[LogTransacciones] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.LogTransacciones tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[LogTransacciones] DROP CONSTRAINT IF EXISTS [DF_LogTransacciones_IdEntidad];
    ALTER TABLE [Seguridad].[LogTransacciones] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[PestanaRol]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[PestanaRol] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.PestanaRol tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[PestanaRol] DROP CONSTRAINT IF EXISTS [DF_PestanaRol_IdEntidad];
    ALTER TABLE [Seguridad].[PestanaRol] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[Sesiones]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[Sesiones] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.Sesiones tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[Sesiones] DROP CONSTRAINT IF EXISTS [DF_Sesiones_IdEntidad];
    ALTER TABLE [Seguridad].[Sesiones] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[SincronizacionProveedor]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[SincronizacionProveedor] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.SincronizacionProveedor tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[SincronizacionProveedor] DROP CONSTRAINT IF EXISTS [DF_SincronizacionProveedor_IdEntidad];
    ALTER TABLE [Seguridad].[SincronizacionProveedor] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[SolicitudAprobacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[SolicitudAprobacion] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.SolicitudAprobacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[SolicitudAprobacion] DROP CONSTRAINT IF EXISTS [DF_SolicitudAprobacion_IdEntidad];
    ALTER TABLE [Seguridad].[SolicitudAprobacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Seguridad].[SolicitudAprobacionEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Seguridad].[SolicitudAprobacionEvento] WHERE IdEntidad <> 1) THROW 57952, N''Seguridad.SolicitudAprobacionEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Seguridad].[SolicitudAprobacionEvento] DROP CONSTRAINT IF EXISTS [DF_SolicitudAprobacionEvento_IdEntidad];
    ALTER TABLE [Seguridad].[SolicitudAprobacionEvento] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'AccesoFuncionRol', N'Propia'),
    (N'AprobacionAplicada', N'Propia'),
    (N'Bloqueos', N'Propia'),
    (N'ContextoAgenciaSesion', N'Propia'),
    (N'E607CatalogoPropiedad', N'Com' + NCHAR(250) + N'n'),
    (N'InterbancariaCorrelacion', N'Propia'),
    (N'LogTransacciones', N'Propia'),
    (N'PestanaRol', N'Propia'),
    (N'SesionActividad', N'T' + NCHAR(233) + N'cnica'),
    (N'Sesiones', N'Propia'),
    (N'SesionesATMRevocadas', N'T' + NCHAR(233) + N'cnica'),
    (N'SesionInvalidada', N'T' + NCHAR(233) + N'cnica'),
    (N'SincronizacionProveedor', N'Propia'),
    (N'SolicitudAprobacion', N'Propia'),
    (N'SolicitudAprobacionEvento', N'Propia'),
    (N'TransaccionesInterfaz', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Seguridad'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
