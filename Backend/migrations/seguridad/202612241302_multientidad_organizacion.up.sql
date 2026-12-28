/* Multientidad, fase 1: SeguridadDB, esquema Organizacion. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Organizacion].[UsuarioAgencia]', N'U') IS NULL THROW 57950, N'Falta la tabla Organizacion.UsuarioAgencia.', 1;
IF COL_LENGTH(N'[Organizacion].[UsuarioAgencia]', N'IdEntidad') IS NULL
    ALTER TABLE [Organizacion].[UsuarioAgencia] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_UsuarioAgencia_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Organizacion].[UsuarioAgenciaHistorial]', N'U') IS NULL THROW 57950, N'Falta la tabla Organizacion.UsuarioAgenciaHistorial.', 1;
IF COL_LENGTH(N'[Organizacion].[UsuarioAgenciaHistorial]', N'IdEntidad') IS NULL
    ALTER TABLE [Organizacion].[UsuarioAgenciaHistorial] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_UsuarioAgenciaHistorial_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Organizacion].[Usuarios]', N'U') IS NULL THROW 57950, N'Falta la tabla Organizacion.Usuarios.', 1;
IF COL_LENGTH(N'[Organizacion].[Usuarios]', N'IdEntidad') IS NULL
    ALTER TABLE [Organizacion].[Usuarios] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Usuarios_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Organizacion].[UsuarioAtajoInicio]', N'U') IS NOT NULL AND COL_LENGTH(N'[Organizacion].[UsuarioAtajoInicio]', N'IdEntidad') IS NULL
    ALTER TABLE [Organizacion].[UsuarioAtajoInicio] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_UsuarioAtajoInicio_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'UsuarioAgencia', N'Propia'),
    (N'UsuarioAgenciaHistorial', N'Propia'),
    (N'Usuarios', N'Propia'),
    (N'UsuarioAtajoInicio', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Organizacion'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Organizacion].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Organizacion].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Organizacion].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Organizacion].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Organizacion sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
