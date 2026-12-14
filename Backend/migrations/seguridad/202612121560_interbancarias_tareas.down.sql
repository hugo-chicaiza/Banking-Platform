SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58230,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Sistema.TareaEjecucion WITH(UPDLOCK,HOLDLOCK)
    WHERE Codigo IN ('TIB_RESULTADOS','TIB_RECORDATORIO_NO_ENVIADAS','TIB_CONCILIACION'))
    THROW 58232,N'La reversión eliminaría el vínculo con el historial de ejecución.',1;
DELETE Sistema.Tarea WHERE Modulo='Interbancarias'
    AND Codigo IN ('TIB_RESULTADOS','TIB_RECORDATORIO_NO_ENVIADAS','TIB_CONCILIACION');
COMMIT TRANSACTION;
