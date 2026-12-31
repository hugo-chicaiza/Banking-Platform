-- multientidad: una-vez
/* Revierte organo y motivos del voto. Se niega si ya hay votos que los registran. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57993, N'Confirme CooperativaDB como destino.', 1;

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

IF COL_LENGTH(N'Credito.CreditoAprobacion', N'Motivos') IS NOT NULL
BEGIN
    DECLARE @n0 int;
    EXEC sys.sp_executesql
        N'SELECT @n = COUNT(*) FROM Credito.CreditoAprobacion WHERE Motivos IS NOT NULL OR Organo IS NOT NULL OR Ponderacion IS NOT NULL',
        N'@n int OUTPUT', @n0 OUTPUT;
    IF @n0 > 0 THROW 57996, N'La reversion eliminaria motivos de aprobacion.', 1;
    ALTER TABLE Credito.CreditoAprobacion DROP CONSTRAINT CK_CreditoAprobacion_Motivos, CK_CreditoAprobacion_Organo, CK_CreditoAprobacion_Ponderacion;
    ALTER TABLE Credito.CreditoAprobacion DROP COLUMN Motivos, Organo, Ponderacion;
END;
IF COL_LENGTH(N'Credito.CreditoRevisionVoto', N'Motivos') IS NOT NULL
BEGIN
    DECLARE @n1 int;
    EXEC sys.sp_executesql
        N'SELECT @n = COUNT(*) FROM Credito.CreditoRevisionVoto WHERE Motivos IS NOT NULL OR Organo IS NOT NULL OR Ponderacion IS NOT NULL',
        N'@n int OUTPUT', @n1 OUTPUT;
    IF @n1 > 0 THROW 57996, N'La reversion eliminaria motivos de aprobacion.', 1;
    ALTER TABLE Credito.CreditoRevisionVoto DROP CONSTRAINT CK_CreditoRevisionVoto_Motivos, CK_CreditoRevisionVoto_Organo, CK_CreditoRevisionVoto_Ponderacion;
    ALTER TABLE Credito.CreditoRevisionVoto DROP COLUMN Motivos, Organo, Ponderacion;
END;
IF @encender IS NOT NULL EXEC sys.sp_executesql @encender;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
