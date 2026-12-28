/* Multientidad, fase 1: CooperativaDB, esquema Clientes. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Clientes].[AdjuntoAlta]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.AdjuntoAlta.', 1;
IF COL_LENGTH(N'[Clientes].[AdjuntoAlta]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[AdjuntoAlta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_AdjuntoAlta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[Cliente]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.Cliente.', 1;
IF COL_LENGTH(N'[Clientes].[Cliente]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[Cliente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Cliente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ClienteArchivo]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ClienteArchivo.', 1;
IF COL_LENGTH(N'[Clientes].[ClienteArchivo]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ClienteArchivo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClienteArchivo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ClienteDocumento]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ClienteDocumento.', 1;
IF COL_LENGTH(N'[Clientes].[ClienteDocumento]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ClienteDocumento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClienteDocumento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ClienteEmail]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ClienteEmail.', 1;
IF COL_LENGTH(N'[Clientes].[ClienteEmail]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ClienteEmail] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClienteEmail_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ClienteRelacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ClienteRelacion.', 1;
IF COL_LENGTH(N'[Clientes].[ClienteRelacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ClienteRelacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClienteRelacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ClientesHis]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ClientesHis.', 1;
IF COL_LENGTH(N'[Clientes].[ClientesHis]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ClientesHis] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ClientesHis_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ConsentimientoEmpresarial]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ConsentimientoEmpresarial.', 1;
IF COL_LENGTH(N'[Clientes].[ConsentimientoEmpresarial]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ConsentimientoEmpresarial] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ConsentimientoEmpresarial_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[ContactoTutor]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.ContactoTutor.', 1;
IF COL_LENGTH(N'[Clientes].[ContactoTutor]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[ContactoTutor] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ContactoTutor_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[Direcciones]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.Direcciones.', 1;
IF COL_LENGTH(N'[Clientes].[Direcciones]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[Direcciones] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Direcciones_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RepresentacionEmpresarial]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RepresentacionEmpresarial.', 1;
IF COL_LENGTH(N'[Clientes].[RepresentacionEmpresarial]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RepresentacionEmpresarial] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RepresentacionEmpresarial_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RepresentanteEmpresarial]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RepresentanteEmpresarial.', 1;
IF COL_LENGTH(N'[Clientes].[RepresentanteEmpresarial]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RepresentanteEmpresarial] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RepresentanteEmpresarial_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RiesgoCliente]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RiesgoCliente.', 1;
IF COL_LENGTH(N'[Clientes].[RiesgoCliente]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RiesgoCliente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RiesgoCliente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RiesgoClienteAntecedente]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RiesgoClienteAntecedente.', 1;
IF COL_LENGTH(N'[Clientes].[RiesgoClienteAntecedente]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RiesgoClienteAntecedente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RiesgoClienteAntecedente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RiesgoEvaluacionIntento]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RiesgoEvaluacionIntento.', 1;
IF COL_LENGTH(N'[Clientes].[RiesgoEvaluacionIntento]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RiesgoEvaluacionIntento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RiesgoEvaluacionIntento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[RiesgoReevaluacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.RiesgoReevaluacion.', 1;
IF COL_LENGTH(N'[Clientes].[RiesgoReevaluacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[RiesgoReevaluacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RiesgoReevaluacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[SeguimientoTarea]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.SeguimientoTarea.', 1;
IF COL_LENGTH(N'[Clientes].[SeguimientoTarea]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[SeguimientoTarea] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SeguimientoTarea_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Clientes].[TramiteAlta]', N'U') IS NULL THROW 57950, N'Falta la tabla Clientes.TramiteAlta.', 1;
IF COL_LENGTH(N'[Clientes].[TramiteAlta]', N'IdEntidad') IS NULL
    ALTER TABLE [Clientes].[TramiteAlta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TramiteAlta_IdEntidad] DEFAULT (1);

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Clientes'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Clientes].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Clientes sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
