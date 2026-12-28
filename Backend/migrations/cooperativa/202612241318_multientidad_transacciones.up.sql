/* Multientidad, fase 1: CooperativaDB, esquema Transacciones. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Transacciones].[Comisiones]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.Comisiones.', 1;
IF COL_LENGTH(N'[Transacciones].[Comisiones]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[Comisiones] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Comisiones_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ComisionImpuesto]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ComisionImpuesto.', 1;
IF COL_LENGTH(N'[Transacciones].[ComisionImpuesto]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ComisionImpuesto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ComisionImpuesto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ComisionTipoTransaccion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ComisionTipoTransaccion.', 1;
IF COL_LENGTH(N'[Transacciones].[ComisionTipoTransaccion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ComisionTipoTransaccion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ComisionTipoTransaccion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ComisionValor]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ComisionValor.', 1;
IF COL_LENGTH(N'[Transacciones].[ComisionValor]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ComisionValor] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ComisionValor_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ComprobanteImpresion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ComprobanteImpresion.', 1;
IF COL_LENGTH(N'[Transacciones].[ComprobanteImpresion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ComprobanteImpresion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ComprobanteImpresion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ExoneracionComision]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ExoneracionComision.', 1;
IF COL_LENGTH(N'[Transacciones].[ExoneracionComision]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ExoneracionComision] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ExoneracionComision_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[IntencionInterbancaria]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.IntencionInterbancaria.', 1;
IF COL_LENGTH(N'[Transacciones].[IntencionInterbancaria]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[IntencionInterbancaria] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_IntencionInterbancaria_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaAuxiliar]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaAuxiliar.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaAuxiliar]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaAuxiliar] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaAuxiliar_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaConciliacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaConciliacion.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaConciliacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaConciliacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaConciliacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaConfiguracion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaConfiguracion.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaConfiguracion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaConfiguracion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaConfiguracion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaEfecto]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaEfecto.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaEfecto]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaEfecto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaEfecto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaEvento.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaEvento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaResolucion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaResolucion.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaResolucion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaResolucion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaResolucion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaResultado]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaResultado.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaResultado]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaResultado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaResultado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaTrabajo]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaTrabajo.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTrabajo]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaTrabajo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaTrabajo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaTransitoAuxiliar]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaTransitoAuxiliar.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoAuxiliar]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaTransitoAuxiliar] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaTransitoAuxiliar_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaTransitoConciliacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaTransitoConciliacion.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoConciliacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaTransitoConciliacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaTransitoConciliacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[InterbancariaTransitoDiferencia]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.InterbancariaTransitoDiferencia.', 1;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoDiferencia]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[InterbancariaTransitoDiferencia] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_InterbancariaTransitoDiferencia_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[LoteInterbancario]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.LoteInterbancario.', 1;
IF COL_LENGTH(N'[Transacciones].[LoteInterbancario]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[LoteInterbancario] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_LoteInterbancario_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[OrdenInterbancaria]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.OrdenInterbancaria.', 1;
IF COL_LENGTH(N'[Transacciones].[OrdenInterbancaria]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[OrdenInterbancaria] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_OrdenInterbancaria_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[RechazoVentanillaSinCuenta]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.RechazoVentanillaSinCuenta.', 1;
IF COL_LENGTH(N'[Transacciones].[RechazoVentanillaSinCuenta]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[RechazoVentanillaSinCuenta] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_RechazoVentanillaSinCuenta_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[ReintentoVentanilla]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.ReintentoVentanilla.', 1;
IF COL_LENGTH(N'[Transacciones].[ReintentoVentanilla]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[ReintentoVentanilla] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ReintentoVentanilla_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[SecuenciaComprobante]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.SecuenciaComprobante.', 1;
IF COL_LENGTH(N'[Transacciones].[SecuenciaComprobante]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[SecuenciaComprobante] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SecuenciaComprobante_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[SecuenciaDiaria]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.SecuenciaDiaria.', 1;
IF COL_LENGTH(N'[Transacciones].[SecuenciaDiaria]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[SecuenciaDiaria] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SecuenciaDiaria_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[Transaccion]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.Transaccion.', 1;
IF COL_LENGTH(N'[Transacciones].[Transaccion]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[Transaccion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Transaccion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[TransaccionComision]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.TransaccionComision.', 1;
IF COL_LENGTH(N'[Transacciones].[TransaccionComision]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[TransaccionComision] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TransaccionComision_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[TransaccionPersona]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.TransaccionPersona.', 1;
IF COL_LENGTH(N'[Transacciones].[TransaccionPersona]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[TransaccionPersona] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TransaccionPersona_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Transacciones].[TransferenciaRecibida]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.TransferenciaRecibida.', 1;
IF COL_LENGTH(N'[Transacciones].[TransferenciaRecibida]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[TransferenciaRecibida] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TransferenciaRecibida_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'CategoriaServicio', N'Com' + NCHAR(250) + N'n'),
    (N'Comisiones', N'Propia'),
    (N'ComisionImpuesto', N'Propia'),
    (N'ComisionTipoTransaccion', N'Propia'),
    (N'ComisionValor', N'Propia'),
    (N'ComprobanteImpresion', N'Propia'),
    (N'ExoneracionComision', N'Propia'),
    (N'IntencionInterbancaria', N'Propia'),
    (N'InterbancariaAuxiliar', N'Propia'),
    (N'InterbancariaConciliacion', N'Propia'),
    (N'InterbancariaConfiguracion', N'Propia'),
    (N'InterbancariaEfecto', N'Propia'),
    (N'InterbancariaEvento', N'Propia'),
    (N'InterbancariaResolucion', N'Propia'),
    (N'InterbancariaResultado', N'Propia'),
    (N'InterbancariaTrabajo', N'Propia'),
    (N'InterbancariaTransitoAuxiliar', N'Propia'),
    (N'InterbancariaTransitoConciliacion', N'Propia'),
    (N'InterbancariaTransitoDiferencia', N'Propia'),
    (N'LoteInterbancario', N'Propia'),
    (N'OrdenInterbancaria', N'Propia'),
    (N'RechazoVentanillaSinCuenta', N'Propia'),
    (N'ReintentoVentanilla', N'Propia'),
    (N'SecuenciaComprobante', N'Propia'),
    (N'SecuenciaDiaria', N'Propia'),
    (N'TipoTransaccion', N'Com' + NCHAR(250) + N'n'),
    (N'TipoTransaccionCanal', N'Com' + NCHAR(250) + N'n'),
    (N'Transaccion', N'Propia'),
    (N'TransaccionComision', N'Propia'),
    (N'TransaccionPersona', N'Propia'),
    (N'TransferenciaRecibida', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Transacciones'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Transacciones sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
