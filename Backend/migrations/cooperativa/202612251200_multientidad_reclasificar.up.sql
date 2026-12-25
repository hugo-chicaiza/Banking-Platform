/* Multientidad: Credito.Impuesto y Transacciones.CategoriaServicio pasan de Comun a Propia (apuntan
   a Contabilidad.CuentasContables, que es Propia). Las filas actuales quedan en la entidad 1. Repetible.
   Repetir la fase 1 de esos esquemas las devolveria a Comun: repetir despues esta. Reversion: .down.sql. */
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
IF COL_LENGTH(N'[Transacciones].[Comisiones]', N'IdEntidad') IS NULL
    THROW 57950, N'Falta la fase 1.', 1;

IF OBJECT_ID(N'[Credito].[Impuesto]', N'U') IS NULL THROW 57950, N'Falta la tabla Credito.Impuesto.', 1;
IF COL_LENGTH(N'[Credito].[Impuesto]', N'IdEntidad') IS NULL
    ALTER TABLE [Credito].[Impuesto] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_Impuesto_IdEntidad] DEFAULT (1);
EXEC sys.sp_updateextendedproperty @name = N'multientidad', @value = N'Propia',
    @level0type = N'SCHEMA', @level0name = N'Credito', @level1type = N'TABLE', @level1name = N'Impuesto';

IF OBJECT_ID(N'[Transacciones].[CategoriaServicio]', N'U') IS NULL THROW 57950, N'Falta la tabla Transacciones.CategoriaServicio.', 1;
IF COL_LENGTH(N'[Transacciones].[CategoriaServicio]', N'IdEntidad') IS NULL
    ALTER TABLE [Transacciones].[CategoriaServicio] ADD IdEntidad smallint NOT NULL CONSTRAINT [DF_CategoriaServicio_IdEntidad] DEFAULT (1);
EXEC sys.sp_updateextendedproperty @name = N'multientidad', @value = N'Propia',
    @level0type = N'SCHEMA', @level0name = N'Transacciones', @level1type = N'TABLE', @level1name = N'CategoriaServicio';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
