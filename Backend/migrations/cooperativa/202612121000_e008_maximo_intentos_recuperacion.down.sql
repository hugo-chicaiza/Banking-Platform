/* Reversion de 202612121000_e008_maximo_intentos_recuperacion. Solo fuera de produccion.
   Retira la clave y su valor inicial unicamente si ese valor nunca cambio (un solo
   valor, '10', creado por la migracion). Si tiene otros valores se detiene (57822)
   sin tocar nada. Sin la clave el backend vuelve al tope interno de 10. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57821, N'Confirme la base destino de la reversion del tope de reintentos.', 1;
BEGIN TRANSACTION;
DECLARE @clave varchar(60) = 'APR_MAX_INTENTOS_RECUPERACION';
IF EXISTS (
    SELECT 1
    FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK) ON v.IdParametro = p.IdParametro
    WHERE p.Clave = @clave
      AND NOT (v.Valor = '10' AND v.CreadoPor IS NULL AND v.VigenciaDesde = '20260101'))
    THROW 57822, N'APR_MAX_INTENTOS_RECUPERACION tiene valores institucionales: no se revierte.', 1;
DELETE v
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave = @clave;
DELETE FROM Parametros.Parametro WHERE Clave = @clave;
COMMIT TRANSACTION;
