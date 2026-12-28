/* Multientidad, fase 1: CooperativaDB, esquema Credito. Grupo de cada tabla (propiedad extendida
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
IF OBJECT_ID(N'[Credito].[Configuracion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.Configuracion.', 1;
IF COL_LENGTH(N'[Credito].[Configuracion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[Configuracion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Configuracion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[ConsentimientoSeguroPlan]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.ConsentimientoSeguroPlan.', 1;
IF COL_LENGTH(N'[Credito].[ConsentimientoSeguroPlan]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[ConsentimientoSeguroPlan] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ConsentimientoSeguroPlan_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[ConsentimientoSeguroSolicitud]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.ConsentimientoSeguroSolicitud.', 1;
IF COL_LENGTH(N'[Credito].[ConsentimientoSeguroSolicitud]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[ConsentimientoSeguroSolicitud] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ConsentimientoSeguroSolicitud_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[Credito]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.Credito.', 1;
IF COL_LENGTH(N'[Credito].[Credito]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[Credito] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Credito_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoAbonoCuotaAnterior]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoAbonoCuotaAnterior.', 1;
IF COL_LENGTH(N'[Credito].[CreditoAbonoCuotaAnterior]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoAbonoCuotaAnterior] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoAbonoCuotaAnterior_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoAbonoPlan]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoAbonoPlan.', 1;
IF COL_LENGTH(N'[Credito].[CreditoAbonoPlan]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoAbonoPlan] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoAbonoPlan_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoAprobacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoAprobacion.', 1;
IF COL_LENGTH(N'[Credito].[CreditoAprobacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoAprobacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoAprobacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCancelacionEfectivo]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCancelacionEfectivo.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCancelacionEfectivo]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCancelacionEfectivo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCancelacionEfectivo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCarteraEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCarteraEvento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCarteraEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCarteraEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCarteraEvento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoClasificacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoClasificacion.', 1;
IF COL_LENGTH(N'[Credito].[CreditoClasificacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoClasificacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoClasificacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCondicionesAprobacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCondicionesAprobacion.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCondicionesAprobacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCondicionesAprobacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCondicionesAprobacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCorteMensual]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCorteMensual.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCorteMensual]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCorteMensual] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCorteMensual_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuota]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuota.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuota]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuota] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuota_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuotaAbono]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuotaAbono.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuotaAbono]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuotaAbono] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuotaAbono_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuotaMora]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuotaMora.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuotaMora]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuotaMora] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuotaMora_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuotaPago]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuotaPago.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPago]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuotaPago] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuotaPago_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuotaPagoMora]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuotaPagoMora.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPagoMora]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuotaPagoMora] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuotaPagoMora_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoCuotaPagoReverso]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoCuotaPagoReverso.', 1;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPagoReverso]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoCuotaPagoReverso] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoCuotaPagoReverso_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDebitoConsentimiento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDebitoConsentimiento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDebitoConsentimiento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDebitoConsentimiento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDebitoConsentimiento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDebitoIntento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDebitoIntento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDebitoIntento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDebitoIntento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDebitoIntento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDesembolso]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDesembolso.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDesembolso]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDesembolso] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDesembolso_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDevengo]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDevengo.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDevengo]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDevengo] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDevengo_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDevengoDia]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDevengoDia.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDevengoDia]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDevengoDia] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDevengoDia_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoDocumento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoDocumento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoDocumento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoDocumento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoDocumento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoEvento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoEvento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoEvento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoEvento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoEvento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoEvidenciaDesembolso]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoEvidenciaDesembolso.', 1;
IF COL_LENGTH(N'[Credito].[CreditoEvidenciaDesembolso]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoEvidenciaDesembolso] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoEvidenciaDesembolso_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoFirmaSolicitud]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoFirmaSolicitud.', 1;
IF COL_LENGTH(N'[Credito].[CreditoFirmaSolicitud]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoFirmaSolicitud] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoFirmaSolicitud_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoGarante]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoGarante.', 1;
IF COL_LENGTH(N'[Credito].[CreditoGarante]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoGarante] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoGarante_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoMaduracionDetalle]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoMaduracionDetalle.', 1;
IF COL_LENGTH(N'[Credito].[CreditoMaduracionDetalle]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoMaduracionDetalle] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoMaduracionDetalle_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoMaduracionMes]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoMaduracionMes.', 1;
IF COL_LENGTH(N'[Credito].[CreditoMaduracionMes]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoMaduracionMes] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoMaduracionMes_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoPlanAmortizacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoPlanAmortizacion.', 1;
IF COL_LENGTH(N'[Credito].[CreditoPlanAmortizacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoPlanAmortizacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoPlanAmortizacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoPlanDetalleRubro]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoPlanDetalleRubro.', 1;
IF COL_LENGTH(N'[Credito].[CreditoPlanDetalleRubro]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoPlanDetalleRubro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoPlanDetalleRubro_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoPlanDocumento]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoPlanDocumento.', 1;
IF COL_LENGTH(N'[Credito].[CreditoPlanDocumento]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoPlanDocumento] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoPlanDocumento_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoPlanPendiente]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoPlanPendiente.', 1;
IF COL_LENGTH(N'[Credito].[CreditoPlanPendiente]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoPlanPendiente] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoPlanPendiente_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRefinanciacion]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRefinanciacion.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRefinanciacion]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRefinanciacion] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRefinanciacion_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoResumen]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoResumen.', 1;
IF COL_LENGTH(N'[Credito].[CreditoResumen]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoResumen] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoResumen_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRevisionAplicada]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRevisionAplicada.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRevisionAplicada]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRevisionAplicada] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRevisionAplicada_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRevisionInteres]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRevisionInteres.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRevisionInteres]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRevisionInteres] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRevisionInteres_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRevisionProvision]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRevisionProvision.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRevisionProvision]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRevisionProvision] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRevisionProvision_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRevisionSolicitud]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRevisionSolicitud.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRevisionSolicitud]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRevisionSolicitud] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRevisionSolicitud_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoRevisionVoto]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoRevisionVoto.', 1;
IF COL_LENGTH(N'[Credito].[CreditoRevisionVoto]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoRevisionVoto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoRevisionVoto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoSolicitud]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoSolicitud.', 1;
IF COL_LENGTH(N'[Credito].[CreditoSolicitud]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoSolicitud] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoSolicitud_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CreditoSolicitudHistorialEstado]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CreditoSolicitudHistorialEstado.', 1;
IF COL_LENGTH(N'[Credito].[CreditoSolicitudHistorialEstado]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CreditoSolicitudHistorialEstado] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CreditoSolicitudHistorialEstado_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[CuentaPagoRubro]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.CuentaPagoRubro.', 1;
IF COL_LENGTH(N'[Credito].[CuentaPagoRubro]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[CuentaPagoRubro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CuentaPagoRubro_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[Garante]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.Garante.', 1;
IF COL_LENGTH(N'[Credito].[Garante]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[Garante] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Garante_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[GaranteBien]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.GaranteBien.', 1;
IF COL_LENGTH(N'[Credito].[GaranteBien]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[GaranteBien] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_GaranteBien_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[ParametroPolitica]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.ParametroPolitica.', 1;
IF COL_LENGTH(N'[Credito].[ParametroPolitica]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[ParametroPolitica] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ParametroPolitica_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[ReporteBuro]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.ReporteBuro.', 1;
IF COL_LENGTH(N'[Credito].[ReporteBuro]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[ReporteBuro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_ReporteBuro_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[Seguro]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.Seguro.', 1;
IF COL_LENGTH(N'[Credito].[Seguro]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[Seguro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Seguro_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[SituacionFinanciera]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.SituacionFinanciera.', 1;
IF COL_LENGTH(N'[Credito].[SituacionFinanciera]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[SituacionFinanciera] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_SituacionFinanciera_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[TasaInteres]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.TasaInteres.', 1;
IF COL_LENGTH(N'[Credito].[TasaInteres]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[TasaInteres] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TasaInteres_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[TipoCredito]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.TipoCredito.', 1;
IF COL_LENGTH(N'[Credito].[TipoCredito]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[TipoCredito] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TipoCredito_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[TipoCreditoImpuesto]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.TipoCreditoImpuesto.', 1;
IF COL_LENGTH(N'[Credito].[TipoCreditoImpuesto]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[TipoCreditoImpuesto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TipoCreditoImpuesto_IdEntidad] DEFAULT (1);
IF OBJECT_ID(N'[Credito].[TipoCreditoSeguro]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.TipoCreditoSeguro.', 1;
IF COL_LENGTH(N'[Credito].[TipoCreditoSeguro]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[TipoCreditoSeguro] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_TipoCreditoSeguro_IdEntidad] DEFAULT (1);

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES
    (N'Configuracion', N'Propia'),
    (N'ConsentimientoSeguroPlan', N'Propia'),
    (N'ConsentimientoSeguroSolicitud', N'Propia'),
    (N'Credito', N'Propia'),
    (N'CreditoAbonoCuotaAnterior', N'Propia'),
    (N'CreditoAbonoPlan', N'Propia'),
    (N'CreditoAprobacion', N'Propia'),
    (N'CreditoCancelacionEfectivo', N'Propia'),
    (N'CreditoCarteraEvento', N'Propia'),
    (N'CreditoClasificacion', N'Propia'),
    (N'CreditoCondicionesAprobacion', N'Propia'),
    (N'CreditoCorteMensual', N'Propia'),
    (N'CreditoCuota', N'Propia'),
    (N'CreditoCuotaAbono', N'Propia'),
    (N'CreditoCuotaMora', N'Propia'),
    (N'CreditoCuotaPago', N'Propia'),
    (N'CreditoCuotaPagoMora', N'Propia'),
    (N'CreditoCuotaPagoReverso', N'Propia'),
    (N'CreditoDebitoConsentimiento', N'Propia'),
    (N'CreditoDebitoIntento', N'Propia'),
    (N'CreditoDesembolso', N'Propia'),
    (N'CreditoDevengo', N'Propia'),
    (N'CreditoDevengoDia', N'Propia'),
    (N'CreditoDocumento', N'Propia'),
    (N'CreditoEvento', N'Propia'),
    (N'CreditoEvidenciaDesembolso', N'Propia'),
    (N'CreditoFirmaSolicitud', N'Propia'),
    (N'CreditoGarante', N'Propia'),
    (N'CreditoMaduracionDetalle', N'Propia'),
    (N'CreditoMaduracionMes', N'Propia'),
    (N'CreditoPlanAmortizacion', N'Propia'),
    (N'CreditoPlanDetalleRubro', N'Propia'),
    (N'CreditoPlanDocumento', N'Propia'),
    (N'CreditoPlanPendiente', N'Propia'),
    (N'CreditoRefinanciacion', N'Propia'),
    (N'CreditoResumen', N'Propia'),
    (N'CreditoRevisionAplicada', N'Propia'),
    (N'CreditoRevisionInteres', N'Propia'),
    (N'CreditoRevisionProvision', N'Propia'),
    (N'CreditoRevisionSolicitud', N'Propia'),
    (N'CreditoRevisionVoto', N'Propia'),
    (N'CreditoSolicitud', N'Propia'),
    (N'CreditoSolicitudHistorialEstado', N'Propia'),
    (N'CuentaPagoRubro', N'Propia'),
    (N'Garante', N'Propia'),
    (N'GaranteBien', N'Propia'),
    (N'Impuesto', N'Com' + NCHAR(250) + N'n'),
    (N'ParametroPolitica', N'Propia'),
    (N'ReporteBuro', N'Propia'),
    (N'SegmentoCredito', N'Com' + NCHAR(250) + N'n'),
    (N'Seguro', N'Propia'),
    (N'SituacionFinanciera', N'Propia'),
    (N'TasaInteres', N'Propia'),
    (N'TipoCredito', N'Propia'),
    (N'TipoCreditoImpuesto', N'Propia'),
    (N'TipoCreditoSeguro', N'Propia');

DECLARE @sql nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.' + CASE WHEN p.major_id IS NULL THEN N'sp_addextendedproperty' ELSE N'sp_updateextendedproperty' END
        + N' @name=N''multientidad'', @value=N''' + t.Grupo + N''',' + N' @level0type=N''SCHEMA'', @level0name=N''Credito'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

IF EXISTS (SELECT 1 FROM @t AS t
    WHERE t.Grupo = N'Propia' AND OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM sys.columns AS c
          WHERE c.object_id = OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U') AND c.name = N'IdEntidad'
            AND c.system_type_id = TYPE_ID(N'smallint') AND c.is_nullable = 0))
    THROW 57951, N'Hay tablas propias de Credito sin IdEntidad smallint NOT NULL.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
