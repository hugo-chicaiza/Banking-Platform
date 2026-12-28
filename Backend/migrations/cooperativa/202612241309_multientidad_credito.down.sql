/* Reversion de multientidad, fase 1: CooperativaDB, esquema Credito. Se niega si alguna fila es de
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
IF COL_LENGTH(N'[Credito].[Configuracion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[Configuracion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.Configuracion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[Configuracion] DROP CONSTRAINT IF EXISTS [DF_Configuracion_IdEntidad];
    ALTER TABLE [Credito].[Configuracion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[ConsentimientoSeguroPlan]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[ConsentimientoSeguroPlan] WHERE IdEntidad <> 1) THROW 57952, N''Credito.ConsentimientoSeguroPlan tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[ConsentimientoSeguroPlan] DROP CONSTRAINT IF EXISTS [DF_ConsentimientoSeguroPlan_IdEntidad];
    ALTER TABLE [Credito].[ConsentimientoSeguroPlan] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[ConsentimientoSeguroSolicitud]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[ConsentimientoSeguroSolicitud] WHERE IdEntidad <> 1) THROW 57952, N''Credito.ConsentimientoSeguroSolicitud tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[ConsentimientoSeguroSolicitud] DROP CONSTRAINT IF EXISTS [DF_ConsentimientoSeguroSolicitud_IdEntidad];
    ALTER TABLE [Credito].[ConsentimientoSeguroSolicitud] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[Credito]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[Credito] WHERE IdEntidad <> 1) THROW 57952, N''Credito.Credito tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[Credito] DROP CONSTRAINT IF EXISTS [DF_Credito_IdEntidad];
    ALTER TABLE [Credito].[Credito] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoAbonoCuotaAnterior]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoAbonoCuotaAnterior] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoAbonoCuotaAnterior tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoAbonoCuotaAnterior] DROP CONSTRAINT IF EXISTS [DF_CreditoAbonoCuotaAnterior_IdEntidad];
    ALTER TABLE [Credito].[CreditoAbonoCuotaAnterior] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoAbonoPlan]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoAbonoPlan] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoAbonoPlan tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoAbonoPlan] DROP CONSTRAINT IF EXISTS [DF_CreditoAbonoPlan_IdEntidad];
    ALTER TABLE [Credito].[CreditoAbonoPlan] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoAprobacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoAprobacion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoAprobacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoAprobacion] DROP CONSTRAINT IF EXISTS [DF_CreditoAprobacion_IdEntidad];
    ALTER TABLE [Credito].[CreditoAprobacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCancelacionEfectivo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCancelacionEfectivo] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCancelacionEfectivo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCancelacionEfectivo] DROP CONSTRAINT IF EXISTS [DF_CreditoCancelacionEfectivo_IdEntidad];
    ALTER TABLE [Credito].[CreditoCancelacionEfectivo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCarteraEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCarteraEvento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCarteraEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCarteraEvento] DROP CONSTRAINT IF EXISTS [DF_CreditoCarteraEvento_IdEntidad];
    ALTER TABLE [Credito].[CreditoCarteraEvento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoClasificacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoClasificacion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoClasificacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoClasificacion] DROP CONSTRAINT IF EXISTS [DF_CreditoClasificacion_IdEntidad];
    ALTER TABLE [Credito].[CreditoClasificacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCondicionesAprobacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCondicionesAprobacion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCondicionesAprobacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCondicionesAprobacion] DROP CONSTRAINT IF EXISTS [DF_CreditoCondicionesAprobacion_IdEntidad];
    ALTER TABLE [Credito].[CreditoCondicionesAprobacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCorteMensual]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCorteMensual] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCorteMensual tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCorteMensual] DROP CONSTRAINT IF EXISTS [DF_CreditoCorteMensual_IdEntidad];
    ALTER TABLE [Credito].[CreditoCorteMensual] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuota]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuota] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuota tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuota] DROP CONSTRAINT IF EXISTS [DF_CreditoCuota_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuota] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuotaAbono]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuotaAbono] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuotaAbono tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuotaAbono] DROP CONSTRAINT IF EXISTS [DF_CreditoCuotaAbono_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuotaAbono] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuotaMora]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuotaMora] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuotaMora tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuotaMora] DROP CONSTRAINT IF EXISTS [DF_CreditoCuotaMora_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuotaMora] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPago]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuotaPago] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuotaPago tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuotaPago] DROP CONSTRAINT IF EXISTS [DF_CreditoCuotaPago_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuotaPago] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPagoMora]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuotaPagoMora] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuotaPagoMora tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuotaPagoMora] DROP CONSTRAINT IF EXISTS [DF_CreditoCuotaPagoMora_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuotaPagoMora] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoCuotaPagoReverso]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoCuotaPagoReverso] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoCuotaPagoReverso tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoCuotaPagoReverso] DROP CONSTRAINT IF EXISTS [DF_CreditoCuotaPagoReverso_IdEntidad];
    ALTER TABLE [Credito].[CreditoCuotaPagoReverso] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDebitoConsentimiento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDebitoConsentimiento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDebitoConsentimiento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDebitoConsentimiento] DROP CONSTRAINT IF EXISTS [DF_CreditoDebitoConsentimiento_IdEntidad];
    ALTER TABLE [Credito].[CreditoDebitoConsentimiento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDebitoIntento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDebitoIntento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDebitoIntento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDebitoIntento] DROP CONSTRAINT IF EXISTS [DF_CreditoDebitoIntento_IdEntidad];
    ALTER TABLE [Credito].[CreditoDebitoIntento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDesembolso]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDesembolso] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDesembolso tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDesembolso] DROP CONSTRAINT IF EXISTS [DF_CreditoDesembolso_IdEntidad];
    ALTER TABLE [Credito].[CreditoDesembolso] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDevengo]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDevengo] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDevengo tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDevengo] DROP CONSTRAINT IF EXISTS [DF_CreditoDevengo_IdEntidad];
    ALTER TABLE [Credito].[CreditoDevengo] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDevengoDia]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDevengoDia] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDevengoDia tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDevengoDia] DROP CONSTRAINT IF EXISTS [DF_CreditoDevengoDia_IdEntidad];
    ALTER TABLE [Credito].[CreditoDevengoDia] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoDocumento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoDocumento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoDocumento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoDocumento] DROP CONSTRAINT IF EXISTS [DF_CreditoDocumento_IdEntidad];
    ALTER TABLE [Credito].[CreditoDocumento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoEvento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoEvento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoEvento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoEvento] DROP CONSTRAINT IF EXISTS [DF_CreditoEvento_IdEntidad];
    ALTER TABLE [Credito].[CreditoEvento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoEvidenciaDesembolso]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoEvidenciaDesembolso] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoEvidenciaDesembolso tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoEvidenciaDesembolso] DROP CONSTRAINT IF EXISTS [DF_CreditoEvidenciaDesembolso_IdEntidad];
    ALTER TABLE [Credito].[CreditoEvidenciaDesembolso] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoFirmaSolicitud]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoFirmaSolicitud] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoFirmaSolicitud tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoFirmaSolicitud] DROP CONSTRAINT IF EXISTS [DF_CreditoFirmaSolicitud_IdEntidad];
    ALTER TABLE [Credito].[CreditoFirmaSolicitud] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoGarante]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoGarante] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoGarante tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoGarante] DROP CONSTRAINT IF EXISTS [DF_CreditoGarante_IdEntidad];
    ALTER TABLE [Credito].[CreditoGarante] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoMaduracionDetalle]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoMaduracionDetalle] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoMaduracionDetalle tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoMaduracionDetalle] DROP CONSTRAINT IF EXISTS [DF_CreditoMaduracionDetalle_IdEntidad];
    ALTER TABLE [Credito].[CreditoMaduracionDetalle] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoMaduracionMes]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoMaduracionMes] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoMaduracionMes tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoMaduracionMes] DROP CONSTRAINT IF EXISTS [DF_CreditoMaduracionMes_IdEntidad];
    ALTER TABLE [Credito].[CreditoMaduracionMes] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoPlanAmortizacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoPlanAmortizacion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoPlanAmortizacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoPlanAmortizacion] DROP CONSTRAINT IF EXISTS [DF_CreditoPlanAmortizacion_IdEntidad];
    ALTER TABLE [Credito].[CreditoPlanAmortizacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoPlanDetalleRubro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoPlanDetalleRubro] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoPlanDetalleRubro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoPlanDetalleRubro] DROP CONSTRAINT IF EXISTS [DF_CreditoPlanDetalleRubro_IdEntidad];
    ALTER TABLE [Credito].[CreditoPlanDetalleRubro] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoPlanDocumento]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoPlanDocumento] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoPlanDocumento tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoPlanDocumento] DROP CONSTRAINT IF EXISTS [DF_CreditoPlanDocumento_IdEntidad];
    ALTER TABLE [Credito].[CreditoPlanDocumento] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoPlanPendiente]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoPlanPendiente] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoPlanPendiente tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoPlanPendiente] DROP CONSTRAINT IF EXISTS [DF_CreditoPlanPendiente_IdEntidad];
    ALTER TABLE [Credito].[CreditoPlanPendiente] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRefinanciacion]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRefinanciacion] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRefinanciacion tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRefinanciacion] DROP CONSTRAINT IF EXISTS [DF_CreditoRefinanciacion_IdEntidad];
    ALTER TABLE [Credito].[CreditoRefinanciacion] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoResumen]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoResumen] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoResumen tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoResumen] DROP CONSTRAINT IF EXISTS [DF_CreditoResumen_IdEntidad];
    ALTER TABLE [Credito].[CreditoResumen] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRevisionAplicada]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRevisionAplicada] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRevisionAplicada tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRevisionAplicada] DROP CONSTRAINT IF EXISTS [DF_CreditoRevisionAplicada_IdEntidad];
    ALTER TABLE [Credito].[CreditoRevisionAplicada] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRevisionInteres]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRevisionInteres] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRevisionInteres tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRevisionInteres] DROP CONSTRAINT IF EXISTS [DF_CreditoRevisionInteres_IdEntidad];
    ALTER TABLE [Credito].[CreditoRevisionInteres] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRevisionProvision]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRevisionProvision] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRevisionProvision tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRevisionProvision] DROP CONSTRAINT IF EXISTS [DF_CreditoRevisionProvision_IdEntidad];
    ALTER TABLE [Credito].[CreditoRevisionProvision] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRevisionSolicitud]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRevisionSolicitud] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRevisionSolicitud tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRevisionSolicitud] DROP CONSTRAINT IF EXISTS [DF_CreditoRevisionSolicitud_IdEntidad];
    ALTER TABLE [Credito].[CreditoRevisionSolicitud] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoRevisionVoto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoRevisionVoto] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoRevisionVoto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoRevisionVoto] DROP CONSTRAINT IF EXISTS [DF_CreditoRevisionVoto_IdEntidad];
    ALTER TABLE [Credito].[CreditoRevisionVoto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoSolicitud]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoSolicitud] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoSolicitud tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoSolicitud] DROP CONSTRAINT IF EXISTS [DF_CreditoSolicitud_IdEntidad];
    ALTER TABLE [Credito].[CreditoSolicitud] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CreditoSolicitudHistorialEstado]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CreditoSolicitudHistorialEstado] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CreditoSolicitudHistorialEstado tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CreditoSolicitudHistorialEstado] DROP CONSTRAINT IF EXISTS [DF_CreditoSolicitudHistorialEstado_IdEntidad];
    ALTER TABLE [Credito].[CreditoSolicitudHistorialEstado] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[CuentaPagoRubro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[CuentaPagoRubro] WHERE IdEntidad <> 1) THROW 57952, N''Credito.CuentaPagoRubro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[CuentaPagoRubro] DROP CONSTRAINT IF EXISTS [DF_CuentaPagoRubro_IdEntidad];
    ALTER TABLE [Credito].[CuentaPagoRubro] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[Garante]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[Garante] WHERE IdEntidad <> 1) THROW 57952, N''Credito.Garante tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[Garante] DROP CONSTRAINT IF EXISTS [DF_Garante_IdEntidad];
    ALTER TABLE [Credito].[Garante] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[GaranteBien]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[GaranteBien] WHERE IdEntidad <> 1) THROW 57952, N''Credito.GaranteBien tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[GaranteBien] DROP CONSTRAINT IF EXISTS [DF_GaranteBien_IdEntidad];
    ALTER TABLE [Credito].[GaranteBien] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[ParametroPolitica]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[ParametroPolitica] WHERE IdEntidad <> 1) THROW 57952, N''Credito.ParametroPolitica tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[ParametroPolitica] DROP CONSTRAINT IF EXISTS [DF_ParametroPolitica_IdEntidad];
    ALTER TABLE [Credito].[ParametroPolitica] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[ReporteBuro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[ReporteBuro] WHERE IdEntidad <> 1) THROW 57952, N''Credito.ReporteBuro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[ReporteBuro] DROP CONSTRAINT IF EXISTS [DF_ReporteBuro_IdEntidad];
    ALTER TABLE [Credito].[ReporteBuro] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[Seguro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[Seguro] WHERE IdEntidad <> 1) THROW 57952, N''Credito.Seguro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[Seguro] DROP CONSTRAINT IF EXISTS [DF_Seguro_IdEntidad];
    ALTER TABLE [Credito].[Seguro] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[SituacionFinanciera]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[SituacionFinanciera] WHERE IdEntidad <> 1) THROW 57952, N''Credito.SituacionFinanciera tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[SituacionFinanciera] DROP CONSTRAINT IF EXISTS [DF_SituacionFinanciera_IdEntidad];
    ALTER TABLE [Credito].[SituacionFinanciera] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[TasaInteres]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[TasaInteres] WHERE IdEntidad <> 1) THROW 57952, N''Credito.TasaInteres tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[TasaInteres] DROP CONSTRAINT IF EXISTS [DF_TasaInteres_IdEntidad];
    ALTER TABLE [Credito].[TasaInteres] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[TipoCredito]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[TipoCredito] WHERE IdEntidad <> 1) THROW 57952, N''Credito.TipoCredito tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[TipoCredito] DROP CONSTRAINT IF EXISTS [DF_TipoCredito_IdEntidad];
    ALTER TABLE [Credito].[TipoCredito] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[TipoCreditoImpuesto]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[TipoCreditoImpuesto] WHERE IdEntidad <> 1) THROW 57952, N''Credito.TipoCreditoImpuesto tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[TipoCreditoImpuesto] DROP CONSTRAINT IF EXISTS [DF_TipoCreditoImpuesto_IdEntidad];
    ALTER TABLE [Credito].[TipoCreditoImpuesto] DROP COLUMN IdEntidad;
END;
IF COL_LENGTH(N'[Credito].[TipoCreditoSeguro]', N'IdEntidad') IS NOT NULL
BEGIN
    EXEC sys.sp_executesql N'IF EXISTS (SELECT 1 FROM [Credito].[TipoCreditoSeguro] WHERE IdEntidad <> 1) THROW 57952, N''Credito.TipoCreditoSeguro tiene filas de otra entidad.'', 1;';
    ALTER TABLE [Credito].[TipoCreditoSeguro] DROP CONSTRAINT IF EXISTS [DF_TipoCreditoSeguro_IdEntidad];
    ALTER TABLE [Credito].[TipoCreditoSeguro] DROP COLUMN IdEntidad;
END;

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
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'EXEC sys.sp_dropextendedproperty @name=N''multientidad'',' + N' @level0type=N''SCHEMA'', @level0name=N''Credito'', @level1type=N''TABLE'', @level1name=N''' + t.Tabla + N''';'), N'')
    FROM @t AS t
    JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.minor_id = 0 AND p.name = N'multientidad' AND p.major_id = OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U')
    WHERE OBJECT_ID(N'[Credito].' + QUOTENAME(t.Tabla), N'U') IS NOT NULL);
EXEC sys.sp_executesql @sql;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
