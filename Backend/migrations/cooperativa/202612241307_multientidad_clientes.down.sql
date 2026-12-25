/* Reversion de multientidad, fase 1: CooperativaDB, esquema Clientes. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Clientes].[AdjuntoAlta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[AdjuntoAlta] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.AdjuntoAlta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[AdjuntoAlta] DROP CONSTRAINT IF EXISTS [DF_AdjuntoAlta_IdEntidad];
    ALTER TABLE [Clientes].[AdjuntoAlta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[Cliente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[Cliente] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.Cliente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[Cliente] DROP CONSTRAINT IF EXISTS [DF_Cliente_IdEntidad];
    ALTER TABLE [Clientes].[Cliente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ClienteArchivo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ClienteArchivo] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ClienteArchivo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ClienteArchivo] DROP CONSTRAINT IF EXISTS [DF_ClienteArchivo_IdEntidad];
    ALTER TABLE [Clientes].[ClienteArchivo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ClienteDocumento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ClienteDocumento] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ClienteDocumento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ClienteDocumento] DROP CONSTRAINT IF EXISTS [DF_ClienteDocumento_IdEntidad];
    ALTER TABLE [Clientes].[ClienteDocumento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ClienteEmail]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ClienteEmail] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ClienteEmail tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ClienteEmail] DROP CONSTRAINT IF EXISTS [DF_ClienteEmail_IdEntidad];
    ALTER TABLE [Clientes].[ClienteEmail] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ClienteRelacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ClienteRelacion] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ClienteRelacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ClienteRelacion] DROP CONSTRAINT IF EXISTS [DF_ClienteRelacion_IdEntidad];
    ALTER TABLE [Clientes].[ClienteRelacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ClientesHis]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ClientesHis] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ClientesHis tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ClientesHis] DROP CONSTRAINT IF EXISTS [DF_ClientesHis_IdEntidad];
    ALTER TABLE [Clientes].[ClientesHis] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ConsentimientoEmpresarial]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ConsentimientoEmpresarial] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ConsentimientoEmpresarial tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ConsentimientoEmpresarial] DROP CONSTRAINT IF EXISTS [DF_ConsentimientoEmpresarial_IdEntidad];
    ALTER TABLE [Clientes].[ConsentimientoEmpresarial] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[ContactoTutor]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[ContactoTutor] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.ContactoTutor tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[ContactoTutor] DROP CONSTRAINT IF EXISTS [DF_ContactoTutor_IdEntidad];
    ALTER TABLE [Clientes].[ContactoTutor] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[Direcciones]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[Direcciones] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.Direcciones tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[Direcciones] DROP CONSTRAINT IF EXISTS [DF_Direcciones_IdEntidad];
    ALTER TABLE [Clientes].[Direcciones] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RepresentacionEmpresarial]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RepresentacionEmpresarial] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RepresentacionEmpresarial tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RepresentacionEmpresarial] DROP CONSTRAINT IF EXISTS [DF_RepresentacionEmpresarial_IdEntidad];
    ALTER TABLE [Clientes].[RepresentacionEmpresarial] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RepresentanteEmpresarial]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RepresentanteEmpresarial] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RepresentanteEmpresarial tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RepresentanteEmpresarial] DROP CONSTRAINT IF EXISTS [DF_RepresentanteEmpresarial_IdEntidad];
    ALTER TABLE [Clientes].[RepresentanteEmpresarial] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RiesgoCliente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RiesgoCliente] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RiesgoCliente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RiesgoCliente] DROP CONSTRAINT IF EXISTS [DF_RiesgoCliente_IdEntidad];
    ALTER TABLE [Clientes].[RiesgoCliente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RiesgoClienteAntecedente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RiesgoClienteAntecedente] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RiesgoClienteAntecedente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RiesgoClienteAntecedente] DROP CONSTRAINT IF EXISTS [DF_RiesgoClienteAntecedente_IdEntidad];
    ALTER TABLE [Clientes].[RiesgoClienteAntecedente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RiesgoEvaluacionIntento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RiesgoEvaluacionIntento] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RiesgoEvaluacionIntento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RiesgoEvaluacionIntento] DROP CONSTRAINT IF EXISTS [DF_RiesgoEvaluacionIntento_IdEntidad];
    ALTER TABLE [Clientes].[RiesgoEvaluacionIntento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[RiesgoReevaluacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[RiesgoReevaluacion] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.RiesgoReevaluacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[RiesgoReevaluacion] DROP CONSTRAINT IF EXISTS [DF_RiesgoReevaluacion_IdEntidad];
    ALTER TABLE [Clientes].[RiesgoReevaluacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[SeguimientoTarea]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[SeguimientoTarea] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.SeguimientoTarea tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[SeguimientoTarea] DROP CONSTRAINT IF EXISTS [DF_SeguimientoTarea_IdEntidad];
    ALTER TABLE [Clientes].[SeguimientoTarea] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Clientes].[TramiteAlta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Clientes].[TramiteAlta] WHERE IdEntidad <> 1) THROW 57952, N''Clientes.TramiteAlta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Clientes].[TramiteAlta] DROP CONSTRAINT IF EXISTS [DF_TramiteAlta_IdEntidad];
    ALTER TABLE [Clientes].[TramiteAlta] DROP COLUMN IdEntidad;
END;

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'AdjuntoAlta', N'Propia'),
    (N'Cliente', N'Propia'),
    (N'ClienteArchivo', N'Propia'),
    (N'ClienteDocumento', N'Propia'),
    (N'ClienteEmail', N'Propia'),
    (N'ClienteRelacion', N'Propia'),
    (N'ClientesHis', N'Propia'),
    (N'ConsentimientoEmpresarial', N'Propia'),
    (N'ContactoTutor', N'Propia'),
    (N'Direcciones', N'Propia'),
    (N'RepresentacionEmpresarial', N'Propia'),
    (N'RepresentanteEmpresarial', N'Propia'),
    (N'RiesgoCliente', N'Propia'),
    (N'RiesgoClienteAntecedente', N'Propia'),
    (N'RiesgoEvaluacionIntento', N'Propia'),
    (N'RiesgoReevaluacion', N'Propia'),
    (N'SeguimientoTarea', N'Propia'),
    (N'TramiteAlta', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Clientes'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
