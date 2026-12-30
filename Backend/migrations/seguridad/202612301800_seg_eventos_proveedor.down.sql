-- multientidad: por-entidad
/* NOT-L3.1 (#2185) · Desactiva la tarea y los tipos de evento, y retira la regla; si ya
   generó alertas, la conserva inactiva. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 59110, N'Confirme la base destino.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL OR @entidad < 1 THROW 59110, N'Falta la entidad de la migración.', 1;

BEGIN TRANSACTION;
UPDATE Auditoria.ReglaAlerta SET Estado = 'I'
WHERE IdEntidad = @entidad AND Codigo = 'LOGIN_FALLIDO_USUARIO';
DELETE FROM Auditoria.ReglaAlerta
WHERE IdEntidad = @entidad AND Codigo = 'LOGIN_FALLIDO_USUARIO'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.Alerta
                  WHERE IdEntidad = @entidad AND CodigoRegla = 'LOGIN_FALLIDO_USUARIO');

UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'SEG_EVENTOS_PROVEEDOR';
UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento IN ('SEG_AUTENTICACION_CAMBIADA', 'SEG_ACCESO_INUSUAL');
COMMIT TRANSACTION;
