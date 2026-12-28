/* Reversion de multientidad, fase 1: CooperativaDB, esquema Transacciones. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Transacciones].[Comisiones]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[Comisiones] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.Comisiones tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[Comisiones] DROP CONSTRAINT IF EXISTS [DF_Comisiones_IdEntidad];
    ALTER TABLE [Transacciones].[Comisiones] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ComisionImpuesto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ComisionImpuesto] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ComisionImpuesto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ComisionImpuesto] DROP CONSTRAINT IF EXISTS [DF_ComisionImpuesto_IdEntidad];
    ALTER TABLE [Transacciones].[ComisionImpuesto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ComisionTipoTransaccion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ComisionTipoTransaccion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ComisionTipoTransaccion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ComisionTipoTransaccion] DROP CONSTRAINT IF EXISTS [DF_ComisionTipoTransaccion_IdEntidad];
    ALTER TABLE [Transacciones].[ComisionTipoTransaccion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ComisionValor]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ComisionValor] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ComisionValor tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ComisionValor] DROP CONSTRAINT IF EXISTS [DF_ComisionValor_IdEntidad];
    ALTER TABLE [Transacciones].[ComisionValor] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ComprobanteImpresion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ComprobanteImpresion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ComprobanteImpresion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ComprobanteImpresion] DROP CONSTRAINT IF EXISTS [DF_ComprobanteImpresion_IdEntidad];
    ALTER TABLE [Transacciones].[ComprobanteImpresion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ExoneracionComision]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ExoneracionComision] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ExoneracionComision tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ExoneracionComision] DROP CONSTRAINT IF EXISTS [DF_ExoneracionComision_IdEntidad];
    ALTER TABLE [Transacciones].[ExoneracionComision] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[IntencionInterbancaria]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[IntencionInterbancaria] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.IntencionInterbancaria tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[IntencionInterbancaria] DROP CONSTRAINT IF EXISTS [DF_IntencionInterbancaria_IdEntidad];
    ALTER TABLE [Transacciones].[IntencionInterbancaria] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaAuxiliar]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaAuxiliar] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaAuxiliar tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaAuxiliar] DROP CONSTRAINT IF EXISTS [DF_InterbancariaAuxiliar_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaAuxiliar] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaConciliacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaConciliacion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaConciliacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaConciliacion] DROP CONSTRAINT IF EXISTS [DF_InterbancariaConciliacion_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaConciliacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaConfiguracion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaConfiguracion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaConfiguracion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaConfiguracion] DROP CONSTRAINT IF EXISTS [DF_InterbancariaConfiguracion_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaConfiguracion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaEfecto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaEfecto] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaEfecto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaEfecto] DROP CONSTRAINT IF EXISTS [DF_InterbancariaEfecto_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaEfecto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaEvento] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaEvento] DROP CONSTRAINT IF EXISTS [DF_InterbancariaEvento_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaEvento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaResolucion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaResolucion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaResolucion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaResolucion] DROP CONSTRAINT IF EXISTS [DF_InterbancariaResolucion_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaResolucion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaResultado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaResultado] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaResultado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaResultado] DROP CONSTRAINT IF EXISTS [DF_InterbancariaResultado_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaResultado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTrabajo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaTrabajo] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaTrabajo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaTrabajo] DROP CONSTRAINT IF EXISTS [DF_InterbancariaTrabajo_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaTrabajo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoAuxiliar]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaTransitoAuxiliar] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaTransitoAuxiliar tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaTransitoAuxiliar] DROP CONSTRAINT IF EXISTS [DF_InterbancariaTransitoAuxiliar_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaTransitoAuxiliar] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoConciliacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaTransitoConciliacion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaTransitoConciliacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaTransitoConciliacion] DROP CONSTRAINT IF EXISTS [DF_InterbancariaTransitoConciliacion_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaTransitoConciliacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[InterbancariaTransitoDiferencia]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[InterbancariaTransitoDiferencia] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.InterbancariaTransitoDiferencia tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[InterbancariaTransitoDiferencia] DROP CONSTRAINT IF EXISTS [DF_InterbancariaTransitoDiferencia_IdEntidad];
    ALTER TABLE [Transacciones].[InterbancariaTransitoDiferencia] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[LoteInterbancario]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[LoteInterbancario] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.LoteInterbancario tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[LoteInterbancario] DROP CONSTRAINT IF EXISTS [DF_LoteInterbancario_IdEntidad];
    ALTER TABLE [Transacciones].[LoteInterbancario] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[OrdenInterbancaria]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[OrdenInterbancaria] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.OrdenInterbancaria tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[OrdenInterbancaria] DROP CONSTRAINT IF EXISTS [DF_OrdenInterbancaria_IdEntidad];
    ALTER TABLE [Transacciones].[OrdenInterbancaria] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[RechazoVentanillaSinCuenta]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[RechazoVentanillaSinCuenta] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.RechazoVentanillaSinCuenta tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[RechazoVentanillaSinCuenta] DROP CONSTRAINT IF EXISTS [DF_RechazoVentanillaSinCuenta_IdEntidad];
    ALTER TABLE [Transacciones].[RechazoVentanillaSinCuenta] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[ReintentoVentanilla]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[ReintentoVentanilla] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.ReintentoVentanilla tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[ReintentoVentanilla] DROP CONSTRAINT IF EXISTS [DF_ReintentoVentanilla_IdEntidad];
    ALTER TABLE [Transacciones].[ReintentoVentanilla] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[SecuenciaComprobante]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[SecuenciaComprobante] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.SecuenciaComprobante tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[SecuenciaComprobante] DROP CONSTRAINT IF EXISTS [DF_SecuenciaComprobante_IdEntidad];
    ALTER TABLE [Transacciones].[SecuenciaComprobante] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[SecuenciaDiaria]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[SecuenciaDiaria] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.SecuenciaDiaria tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[SecuenciaDiaria] DROP CONSTRAINT IF EXISTS [DF_SecuenciaDiaria_IdEntidad];
    ALTER TABLE [Transacciones].[SecuenciaDiaria] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[Transaccion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[Transaccion] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.Transaccion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[Transaccion] DROP CONSTRAINT IF EXISTS [DF_Transaccion_IdEntidad];
    ALTER TABLE [Transacciones].[Transaccion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[TransaccionComision]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[TransaccionComision] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.TransaccionComision tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[TransaccionComision] DROP CONSTRAINT IF EXISTS [DF_TransaccionComision_IdEntidad];
    ALTER TABLE [Transacciones].[TransaccionComision] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[TransaccionPersona]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[TransaccionPersona] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.TransaccionPersona tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[TransaccionPersona] DROP CONSTRAINT IF EXISTS [DF_TransaccionPersona_IdEntidad];
    ALTER TABLE [Transacciones].[TransaccionPersona] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Transacciones].[TransferenciaRecibida]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Transacciones].[TransferenciaRecibida] WHERE IdEntidad <> 1) THROW 57952, N''Transacciones.TransferenciaRecibida tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Transacciones].[TransferenciaRecibida] DROP CONSTRAINT IF EXISTS [DF_TransferenciaRecibida_IdEntidad];
    ALTER TABLE [Transacciones].[TransferenciaRecibida] DROP COLUMN IdEntidad;
END;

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Transacciones'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Transacciones].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
