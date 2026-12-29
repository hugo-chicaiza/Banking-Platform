-- multientidad: una-vez
/* PAR-I06: jefe por el que vota un reemplazo en crédito. Repetible. La columna admite
   NULL (voto propio): no toca los votos ya registrados. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoAprobacion', N'IdDelegante') IS NULL
    ALTER TABLE Credito.CreditoAprobacion ADD IdDelegante int NULL;
IF OBJECT_ID(N'Credito.CreditoRevisionVoto') IS NOT NULL
   AND COL_LENGTH(N'Credito.CreditoRevisionVoto', N'IdDelegante') IS NULL
    ALTER TABLE Credito.CreditoRevisionVoto ADD IdDelegante int NULL;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
