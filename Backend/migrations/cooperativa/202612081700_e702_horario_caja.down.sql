/* Retira los parámetros del horario de caja. Se niega si ya se configuró alguno. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57964, 'Confirme la base destino del horario de caja.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
           JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
           WHERE (p.Clave LIKE 'CAJ[_]HORARIO[_]%' OR p.Clave = 'FUNCION_CAJA_HORARIO')
             AND NOT (p.Clave = 'FUNCION_CAJA_HORARIO' AND v.Valor = 'false'
                      AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL))
    THROW 57964, 'El horario de caja ya tiene configuración; no se retira.', 1;
DELETE v FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave = 'FUNCION_CAJA_HORARIO';
DELETE Parametros.Parametro
WHERE Clave LIKE 'CAJ[_]HORARIO[_]%' OR Clave = 'FUNCION_CAJA_HORARIO';
COMMIT;
