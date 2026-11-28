/* E5-06 abajo (solo fuera de producción): conserve las aperturas autorizadas antes de revertir. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57509, 'Falta confirmar la base destino de E5-06 (riesgo automático).', 1;

IF OBJECT_ID('Clientes.RiesgoReevaluacion') IS NOT NULL
   AND EXISTS (SELECT 1 FROM Clientes.RiesgoReevaluacion)
    THROW 57509, 'Conserve las reevaluaciones autorizadas antes de revertir la migracion.', 1;

BEGIN TRANSACTION;
DROP TABLE IF EXISTS Clientes.RiesgoEvaluacionIntento;
DROP TABLE IF EXISTS Clientes.RiesgoReevaluacion;
DROP TABLE IF EXISTS Clientes.RiesgoClienteAntecedente;
COMMIT TRANSACTION;
