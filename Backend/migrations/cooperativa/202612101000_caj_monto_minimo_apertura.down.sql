/* Reversión de 202612101000_caj_monto_minimo_apertura. Solo fuera de producción.
   Borra la clave únicamente si nunca tuvo valores; si tiene alguno se detiene (57742)
   sin tocar nada. Si la clave ya no existe, no hace nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57741, N'Confirme la base destino de la reversión del mínimo de apertura.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1
    FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK) ON v.IdParametro = p.IdParametro
    WHERE p.Clave = 'CAJ_MONTO_MINIMO_APERTURA')
    THROW 57742, N'CAJ_MONTO_MINIMO_APERTURA tiene valores registrados: no se revierte.', 1;
DELETE FROM Parametros.Parametro WHERE Clave = 'CAJ_MONTO_MINIMO_APERTURA';
COMMIT;
