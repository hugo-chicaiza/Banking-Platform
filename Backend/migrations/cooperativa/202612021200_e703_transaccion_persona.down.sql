/* Solo fuera de producción. Se niega si hay personas registradas (evidencia de
   depositantes, terceros y origen de fondos). Conserva el parámetro si tiene valores. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57466, 'Confirme la base destino de la reversion.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.TransaccionPersona WITH (TABLOCKX, HOLDLOCK))
        THROW 57467, ''La reversión perdería la evidencia de personas en ventanilla.'', 1;');
    DROP TABLE Transacciones.TransaccionPersona;
END;
DELETE p FROM Parametros.Parametro p
WHERE p.Clave = 'CAJ_MONTO_ORIGEN_FONDOS'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro = p.IdParametro);
COMMIT;
