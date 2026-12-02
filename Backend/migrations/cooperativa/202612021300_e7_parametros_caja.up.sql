/* E7-03 / E7-04 · Parámetros E0-09 de la ventanilla.
   - CAJ_SERIES_DENOMINACIONES (Lista, SIN valor): valores faciales cuyos billetes exigen
     registrar la serie (CAJ-10), p. ej. ["100.00","50.00"]. Lo decide la institución.
   Banderas del depósito y del retiro en ventanilla:
   Se definen APAGADAS ('false'), como las banderas ATM de 202611172001: crear la bandera no
   habilita la ruta. Encenderla es una decisión institucional (E0-09 o
   scripts/sql/e7/configurar_azure_e7.sql). AdmiteAgencia=1 permite habilitar por agencia.
   Idempotente: no toca banderas ni valores existentes. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57704, 'Confirme la base destino de las banderas de caja.', 1;

BEGIN TRANSACTION;
INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
SELECT s.Clave, 'Caja', s.Descripcion, 'Booleano', 0, 1
FROM (VALUES
    ('FUNCION_CAJA_DEPOSITO', N'Depósito en ventanilla (CAJ-09)'),
    ('FUNCION_CAJA_RETIRO', N'Retiro en ventanilla (CAJ-11)')
) AS s (Clave, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = s.Clave);
INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, 'false', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO')
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK)
               WHERE Clave = 'CAJ_SERIES_DENOMINACIONES')
    INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
    VALUES ('CAJ_SERIES_DENOMINACIONES', 'Caja',
            N'Valores faciales cuyos billetes exigen registrar la serie', 'Lista', 0, 0);
COMMIT;
