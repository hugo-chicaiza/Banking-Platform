-- multientidad: una-vez
/* Reversion de los eventos del expediente. Repetible. */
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
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58301, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

/* Lo ya usado no se borra: se desactiva. Con el aislamiento activo no se ve la bitacora
   de otra cooperativa: no se borra nada. */
IF NOT EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled = 1)
BEGIN
    DELETE t FROM Auditoria.TipoEvento AS t
    WHERE t.CodigoEvento IN
    ('ORG_EXPEDIENTE_CONSULTADO',
    'ORG_DECLARACION_REGISTRADA',
    'ORG_PARENTESCO_REGISTRADO',
    'ORG_PARENTESCO_ANULADO',
    'ORG_DOCUMENTO_CARGADO',
    'ORG_DOCUMENTO_ANULADO',
    'ORG_DOCUMENTO_DESCARGADO')
      AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                      WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
END;
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN
    ('ORG_EXPEDIENTE_CONSULTADO',
    'ORG_DECLARACION_REGISTRADA',
    'ORG_PARENTESCO_REGISTRADO',
    'ORG_PARENTESCO_ANULADO',
    'ORG_DOCUMENTO_CARGADO',
    'ORG_DOCUMENTO_ANULADO',
    'ORG_DOCUMENTO_DESCARGADO');

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
