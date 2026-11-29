SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57622, 'Confirme la base de seguridad para E9-02.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria
    WHERE CodigoEvento IN ('CRE_SITUACION','CRE_DATO_FINANCIERO_LEIDO'))
    THROW 57622, 'Los eventos de E9-02 ya tienen evidencia y no se pueden retirar.', 1;
DELETE FROM Auditoria.TipoEvento WHERE CodigoEvento IN ('CRE_SITUACION','CRE_DATO_FINANCIERO_LEIDO');
COMMIT TRANSACTION;
