/* D10 · Las banderas de ventanilla pasan a ser sensibles (CooperativaDB).
   Solo estas cinco claves: FUNCION_CAJA_APORTE, FUNCION_CAJA_DEPOSITO,
   FUNCION_CAJA_PAGO_REDENCION, FUNCION_CAJA_RETIRO y FUNCION_TRANSACCION_REVERSO.
   - Con EsSensible=1 cada valor nuevo pasa por la cola PAR-EDITAR (E0-08): lo solicita
     un ADMIN y lo aprueba otra persona con el permiso efectivo parametros:aprobar.
   - No cambia valores, historial, AdmiteAgencia ni ninguna otra propiedad, ni otras
     claves (FUNCION_CAJA_HORARIO, FUNCION_COMISION_IMPUESTO, ATM,
     FUNCION_PARAMETRO_APROBACION).
   - Se detiene (57231) si alguna clave tiene un valor programado para despues de hoy
     (America/Guayaquil): ese valor entraria en vigor sin aprobacion. Debe cancelarse o
     dejarse vigente antes de aplicar la migracion.
   - Concurrencia: bloquea las definiciones (UPDLOCK, HOLDLOCK) como la API de
     parametros antes de decidir si un cambio requiere aprobacion; un valor que la API
     registre en paralelo queda antes o despues de la migracion, nunca entre la
     verificacion y el cambio.
   Idempotente: una segunda ejecucion no cambia nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57230, N'Confirme la base destino de D10 (banderas sensibles).', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
   OR OBJECT_ID(N'Parametros.ParametroValor', N'U') IS NULL
    THROW 57230, N'Falta el catalogo de parametros de E0-09.', 1;

DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

BEGIN TRANSACTION;
IF (SELECT COUNT(*)
    FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
      AND p.TipoDato = 'Booleano') <> 5
    THROW 57232, N'Falta alguna de las cinco banderas de ventanilla o no es Booleano.', 1;

IF EXISTS (
    SELECT 1
    FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
      AND p.EsSensible = 0 AND v.Estado = 'A' AND v.VigenciaDesde > @Hoy)
    THROW 57231, N'Hay valores programados a futuro en las banderas de ventanilla: entrarian en vigor sin aprobacion. Revise y cancelelos antes.', 1;

UPDATE p SET EsSensible = 1
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                  'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
  AND p.EsSensible = 0;

IF (SELECT COUNT(*) FROM Parametros.Parametro p
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
      AND p.EsSensible = 1) <> 5
    THROW 57232, N'No se pudo marcar como sensible alguna bandera de ventanilla.', 1;
COMMIT TRANSACTION;
