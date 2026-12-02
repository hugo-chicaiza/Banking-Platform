/* Solo fuera de producción. El tipo se conserva si ya hay eventos registrados con él. */
-- Transacción previa: se rechaza sin tocarla (XACT_ABORT apagado para que THROW no la revierta).
-- El ejecutor E0-01 abre la suya (pyodbc sin autocommit): aplicar con sqlcmd/SSMS en autocommit.
SET XACT_ABORT OFF;
IF @@TRANCOUNT <> 0
    THROW 57719, N'Ejecute la reversión sin una transacción previa.', 1;
SET XACT_ABORT ON;
SET NOCOUNT ON;
-- Base destino: confirmada en SESSION_CONTEXT y con el nombre de la base institucional. Un
-- laboratorio local (no Azure, nombre con _Lab) exige además autorización explícita:
-- EXEC sys.sp_set_session_context N'migration_lab_database', <nombre del laboratorio>.
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57717, N'Confirme la base destino de la reversión.', 1;
IF DB_NAME() <> N'SeguridadDB'
   AND NOT (COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')), N'') = DB_NAME()
            AND DB_NAME() LIKE N'%[_]Lab%'
            AND CONVERT(int, SERVERPROPERTY('EngineEdition')) NOT IN (5, 8))
    THROW 57718, N'Solo SeguridadDB o un laboratorio local autorizado explícitamente.', 1;
BEGIN TRANSACTION;
DELETE t FROM Auditoria.TipoEvento t
WHERE t.CodigoEvento = 'PAR_LIMITE_REGISTRADO'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.Auditoria a WHERE a.CodigoEvento = t.CodigoEvento)
  AND NOT EXISTS (SELECT 1 FROM Auditoria.EventoPendiente p WHERE p.CodigoEvento = t.CodigoEvento)
  AND NOT EXISTS (SELECT 1 FROM Auditoria.AuditoriaArchivo h WHERE h.CodigoEvento = t.CodigoEvento);
COMMIT;
