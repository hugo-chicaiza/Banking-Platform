-- multientidad: una-vez
/* NOT-L3.1 (#2185) · Desactiva la tarea y los tipos de evento. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59110, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'SEG_EVENTOS_PROVEEDOR';
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('SEG_AUTENTICACION_CAMBIADA', 'SEG_ACCESO_INUSUAL');
COMMIT TRANSACTION;
