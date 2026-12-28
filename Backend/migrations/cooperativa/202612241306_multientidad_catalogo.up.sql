/* Multientidad, fase 1: CooperativaDB, esquema Catalogo. Grupo de cada tabla (propiedad extendida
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

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'ActividadEconomica', N'Com' + NCHAR(250) + N'n'),
    (N'Ciudad', N'Com' + NCHAR(250) + N'n'),
    (N'ClaseDocumentoCliente', N'Com' + NCHAR(250) + N'n'),
    (N'CodigosRespuesta', N'Com' + NCHAR(250) + N'n'),
    (N'Denominacion', N'Com' + NCHAR(250) + N'n'),
    (N'Estado', N'Com' + NCHAR(250) + N'n'),
    (N'EstadoEstandar', N'Com' + NCHAR(250) + N'n'),
    (N'InstitucionFinanciera', N'Com' + NCHAR(250) + N'n'),
    (N'InterbancariaMotivoRechazo', N'Com' + NCHAR(250) + N'n'),
    (N'MotivoBloqueoCuenta', N'Com' + NCHAR(250) + N'n'),
    (N'MotivoEstadoCuenta', N'Com' + NCHAR(250) + N'n'),
    (N'MotivoEstadoTarjeta', N'Com' + NCHAR(250) + N'n'),
    (N'Paises', N'Com' + NCHAR(250) + N'n'),
    (N'SistemaAmortizacion', N'Com' + NCHAR(250) + N'n'),
    (N'TipoAntecedente', N'Com' + NCHAR(250) + N'n'),
    (N'TipoDireccion', N'Com' + NCHAR(250) + N'n'),
    (N'TipoDocumentoIdentidad', N'Com' + NCHAR(250) + N'n'),
    (N'TipoRelacionCliente', N'Com' + NCHAR(250) + N'n'),
    (N'TipoRetencion', N'Com' + NCHAR(250) + N'n');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Catalogo'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Catalogo].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Catalogo].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
