/* Reversa de 202612151000_atm_auditoria_eventos_reglas. Solo fuera de producción.
   Retira reglas sin alertas y tipos de evento sin registros en la bitácora. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57209,'Falta confirmar la base destino de la migracion.',1;
BEGIN TRANSACTION;
DELETE r FROM Auditoria.ReglaAlerta AS r
WHERE r.Codigo IN ('ATM_CUADRE_DIFERENCIA','ATM_REVERSOS_REPETIDOS','ATM_AUTH_FALLIDA_RAFAGA','ATM_FUERA_DE_SERVICIO')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.Alerta AS a WHERE a.CodigoRegla = r.Codigo);
DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento IN ('ATM_CUADRE','ATM_CAMBIO_PIN','ATM_AUTH_FALLIDA','ATM_AUTH_BLOQUEO','ATM_CONSULTA')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                  WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
COMMIT TRANSACTION;
