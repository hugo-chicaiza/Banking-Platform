-- multientidad: una-vez
/* #845 · Retira la tabla y sus parámetros solo si no guardan operaciones ni valores. Antes se
   revierte 202612291601 en cada entidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.OperacionInusual', N'U') IS NOT NULL
BEGIN
    -- Sin los predicados se ven las filas de todas las entidades; si hay alguna, todo se revierte.
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        DROP FILTER PREDICATE ON Transacciones.OperacionInusual,
        DROP BLOCK PREDICATE ON Transacciones.OperacionInusual;');
    IF EXISTS (SELECT 1 FROM Transacciones.OperacionInusual WITH (TABLOCKX, HOLDLOCK))
        THROW 57952, N'No se pueden descartar operaciones registradas.', 1;
    DROP TABLE Transacciones.OperacionInusual;
END;
-- Con valores de otra entidad, la clave foránea detiene la reversión.
DELETE FROM Parametros.Parametro
WHERE Clave IN ('FUNCION_TRANSACCION_INUSUAL', 'TRX_INUSUAL_MULTIPLO', 'TRX_INUSUAL_VENTANA_DIAS',
                'TRX_INUSUAL_MINIMO_HISTORIAL', 'TRX_INUSUAL_MONTO_MINIMO',
                'TRX_INUSUAL_MONTO_SIN_HISTORIAL', 'TRX_INUSUAL_PLAZO_HORAS');
COMMIT TRANSACTION;
