/* CAJ · Monto mínimo de la dotación INICIAL de una ventanilla (E0-09).
   - CAJ_MONTO_MINIMO_APERTURA (Decimal, USD, mínimo 0.01) se define SIN valor: mientras no
     tenga un valor vigente no se exige mínimo. El monto lo decide la institución; la
     propuesta de $5.000 se ensaya con scripts/sql/caja_limites/verificar_limites_efectivo.sql
     y se solicita por la API (no se carga aquí).
   - EsSensible=1: cada valor pasa por la cola de aprobación E1-10 (otra persona aprueba).
   - AdmiteAgencia=1: el valor de una agencia prevalece sobre el institucional.
   El máximo sigue siendo Caja.CajaFisica.LimiteEfectivoCaja (CK_CajaFisica_LimiteEfectivo ya
   exige NULL o > 0); el backend impide que el mínimo efectivo de una agencia supere el
   máximo de alguna de sus cajas activas.
   Idempotente: no toca la clave si ya existe. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57740, 'Confirme la base destino del mínimo de apertura de caja.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK)
               WHERE Clave = 'CAJ_MONTO_MINIMO_APERTURA')
    INSERT Parametros.Parametro
        (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, EsSensible, AdmiteAgencia)
    VALUES ('CAJ_MONTO_MINIMO_APERTURA', 'Caja',
            N'Monto mínimo de la dotación inicial de una ventanilla',
            'Decimal', 'USD', 0.01, 1, 1);
COMMIT;
