-- multientidad: una-vez
/* Revierte el delegante del voto. Se niega si ya hay votos por encargo. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
-- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar las de
-- todas las entidades. Es transaccional; un rechazo la deja como estaba.
DECLARE @politicas nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'ALTER SECURITY POLICY '
        + QUOTENAME(SCHEMA_NAME(schema_id)) + N'.' + QUOTENAME(name)
        + N' WITH (STATE = OFF);'), N'')
    FROM sys.security_policies WHERE is_enabled = 1 AND schema_id = SCHEMA_ID(N'Aislamiento'));
DECLARE @encender nvarchar(max) = REPLACE(@politicas, N'STATE = OFF', N'STATE = ON');
IF @politicas IS NOT NULL EXEC sys.sp_executesql @politicas;

IF COL_LENGTH(N'Credito.CreditoAprobacion', N'IdDelegante') IS NOT NULL
BEGIN
    DECLARE @n int;
    EXEC sys.sp_executesql
        N'SELECT @n = COUNT(*) FROM Credito.CreditoAprobacion WHERE IdDelegante IS NOT NULL',
        N'@n int OUTPUT', @n OUTPUT;
    IF @n > 0 THROW 57992, N'La reversion eliminaria votos por encargo.', 1;
    ALTER TABLE Credito.CreditoAprobacion DROP COLUMN IdDelegante;
END;
IF COL_LENGTH(N'Credito.CreditoRevisionVoto', N'IdDelegante') IS NOT NULL
BEGIN
    DECLARE @m int;
    EXEC sys.sp_executesql
        N'SELECT @m = COUNT(*) FROM Credito.CreditoRevisionVoto WHERE IdDelegante IS NOT NULL',
        N'@m int OUTPUT', @m OUTPUT;
    IF @m > 0 THROW 57992, N'La reversion eliminaria votos por encargo.', 1;
    ALTER TABLE Credito.CreditoRevisionVoto DROP COLUMN IdDelegante;
END;
IF @encender IS NOT NULL EXEC sys.sp_executesql @encender;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
