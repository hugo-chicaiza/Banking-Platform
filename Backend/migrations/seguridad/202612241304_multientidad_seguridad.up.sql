/* Multientidad, fase 1: SeguridadDB, esquema Seguridad. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Seguridad].[AccesoFuncionRol]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.AccesoFuncionRol.', 1;
IF COL_LENGTH(N'[Seguridad].[AccesoFuncionRol]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[AccesoFuncionRol] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AccesoFuncionRol_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[AprobacionAplicada]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.AprobacionAplicada.', 1;
IF COL_LENGTH(N'[Seguridad].[AprobacionAplicada]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[AprobacionAplicada] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AprobacionAplicada_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[Bloqueos]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.Bloqueos.', 1;
IF COL_LENGTH(N'[Seguridad].[Bloqueos]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[Bloqueos] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Bloqueos_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[ContextoAgenciaSesion]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.ContextoAgenciaSesion.', 1;
IF COL_LENGTH(N'[Seguridad].[ContextoAgenciaSesion]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[ContextoAgenciaSesion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ContextoAgenciaSesion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[InterbancariaCorrelacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.InterbancariaCorrelacion.', 1;
IF COL_LENGTH(N'[Seguridad].[InterbancariaCorrelacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[InterbancariaCorrelacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaCorrelacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[LogTransacciones]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.LogTransacciones.', 1;
IF COL_LENGTH(N'[Seguridad].[LogTransacciones]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[LogTransacciones] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_LogTransacciones_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[PestanaRol]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.PestanaRol.', 1;
IF COL_LENGTH(N'[Seguridad].[PestanaRol]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[PestanaRol] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_PestanaRol_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[Sesiones]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.Sesiones.', 1;
IF COL_LENGTH(N'[Seguridad].[Sesiones]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[Sesiones] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Sesiones_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[SincronizacionProveedor]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.SincronizacionProveedor.', 1;
IF COL_LENGTH(N'[Seguridad].[SincronizacionProveedor]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[SincronizacionProveedor] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SincronizacionProveedor_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[SolicitudAprobacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.SolicitudAprobacion.', 1;
IF COL_LENGTH(N'[Seguridad].[SolicitudAprobacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[SolicitudAprobacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudAprobacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Seguridad].[SolicitudAprobacionEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Seguridad.SolicitudAprobacionEvento.', 1;
IF COL_LENGTH(N'[Seguridad].[SolicitudAprobacionEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Seguridad].[SolicitudAprobacionEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SolicitudAprobacionEvento_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Seguridad'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Seguridad].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Seguridad sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
