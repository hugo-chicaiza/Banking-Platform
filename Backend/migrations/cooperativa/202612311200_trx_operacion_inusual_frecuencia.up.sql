-- multientidad: una-vez
/* #845 · La frecuencia entra en el perfil: la operación guarda los envíos del día y su límite, y
   se retiene por monto o por cantidad. Los valores iniciales del parámetro van en 202612311201.
   Aplicar antes de desplegar el backend, que escribe las columnas nuevas. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58470, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Transacciones.OperacionInusual', N'U') IS NULL
   OR NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'TRX_INUSUAL_MULTIPLO')
    THROW 58471, N'Se requieren las operaciones inusuales (202612291600).', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.OperacionInusual', N'CantidadDia') IS NULL
    ALTER TABLE Transacciones.OperacionInusual ADD CantidadDia int NULL, LimiteCantidad int NULL;
ALTER TABLE Transacciones.OperacionInusual DROP CONSTRAINT IF EXISTS CK_OperacionInusual_Perfil;
-- Los IS NOT NULL importan: un CHECK de resultado desconocido deja pasar la fila.
EXEC(N'ALTER TABLE Transacciones.OperacionInusual WITH CHECK
    ADD CONSTRAINT CK_OperacionInusual_Perfil CHECK (
        PerfilCantidad >= 0 AND PerfilPromedio >= 0 AND Limite > 0
        AND ((CantidadDia IS NULL AND LimiteCantidad IS NULL)
             OR (CantidadDia IS NOT NULL AND LimiteCantidad IS NOT NULL
                 AND CantidadDia > 0 AND LimiteCantidad > 0))
        AND (Acumulado > Limite
             OR (CantidadDia IS NOT NULL AND LimiteCantidad IS NOT NULL
                 AND CantidadDia > LimiteCantidad)));');

-- Sensible: cada cambio pasa por la cola PAR-EDITAR.
INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible, AdmiteAgencia)
SELECT 'TRX_INUSUAL_CANTIDAD_MINIMA', 'Transacciones',
       N'Envíos a terceros en 24 horas que no se consultan al cliente', 'Entero', 'operaciones',
       1, 1000, 1, 0
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = 'TRX_INUSUAL_CANTIDAD_MINIMA');
COMMIT TRANSACTION;
