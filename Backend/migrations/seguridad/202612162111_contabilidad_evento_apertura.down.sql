/* E4-08 (#386) · Retira el evento si no tiene evidencia en la bitácora. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57920, 'Confirme SeguridadDB antes de retirar el evento de apertura.', 1;

DELETE t FROM Auditoria.TipoEvento AS t
WHERE t.CodigoEvento = 'CON_APERTURA'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a WHERE a.CodigoEvento = t.CodigoEvento);
