-- multientidad: una-vez
/* BPM-I01.2: organo de quien vota y exigencia (nivel, firmas, organos y motivos) con la que
   voto. Repetible. Las columnas admiten NULL: no toca los votos ya registrados.
   Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57993, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoAprobacion', N'U') IS NOT NULL
BEGIN
    IF COL_LENGTH(N'Credito.CreditoAprobacion', N'Organo') IS NULL
        ALTER TABLE Credito.CreditoAprobacion ADD Organo varchar(25) NULL
            CONSTRAINT CK_CreditoAprobacion_Organo CHECK (Organo IN ('ConsejoAdministracion','Gerencia'));
    IF COL_LENGTH(N'Credito.CreditoAprobacion', N'Motivos') IS NULL
        ALTER TABLE Credito.CreditoAprobacion ADD Motivos nvarchar(max) NULL
            CONSTRAINT CK_CreditoAprobacion_Motivos CHECK (ISJSON(Motivos) = 1);
END;
IF OBJECT_ID(N'Credito.CreditoRevisionVoto', N'U') IS NOT NULL
BEGIN
    IF COL_LENGTH(N'Credito.CreditoRevisionVoto', N'Organo') IS NULL
        ALTER TABLE Credito.CreditoRevisionVoto ADD Organo varchar(25) NULL
            CONSTRAINT CK_CreditoRevisionVoto_Organo CHECK (Organo IN ('ConsejoAdministracion','Gerencia'));
    IF COL_LENGTH(N'Credito.CreditoRevisionVoto', N'Motivos') IS NULL
        ALTER TABLE Credito.CreditoRevisionVoto ADD Motivos nvarchar(max) NULL
            CONSTRAINT CK_CreditoRevisionVoto_Motivos CHECK (ISJSON(Motivos) = 1);
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
