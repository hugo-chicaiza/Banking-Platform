/* E0-08 · Tope de reintentos automaticos de una solicitud aprobada (APR_RECUPERACION).
   - APR_MAX_INTENTOS_RECUPERACION (Entero, 1..100): al alcanzarlo la tarea deja de
     aplicar la solicitud. Solo la cierra como Ejecutada si la base destino ya tiene el
     comprobante; si no, queda para la resolucion administrativa (cerrar-fallida).
   - Valor inicial 10 (con el ciclo de 60 s, unos 10 minutos de reintentos). Es una
     propuesta tecnica: la institucion puede cambiarlo por la API de parametros.
   - EsSensible=1: cada cambio de valor pasa por la cola de aprobacion (E1-10).
   - Sin esta clave el backend usa el mismo tope de 10; nunca reintenta sin limite.
   Idempotente: no toca la clave ni sus valores si ya existen. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57820, N'Confirme la base destino del tope de reintentos de E0-08.', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
    THROW 57820, N'Falta el catalogo de parametros de E0-09.', 1;

BEGIN TRANSACTION;
DECLARE @clave varchar(60) = 'APR_MAX_INTENTOS_RECUPERACION';
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK) WHERE Clave = @clave)
    INSERT Parametros.Parametro
        (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible, AdmiteAgencia)
    VALUES (@clave, 'Aprobaciones',
            N'Reintentos automaticos de una solicitud aprobada antes de exigir resolucion administrativa',
            'Entero', 'intentos', 1, 100, 1, 0);

INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, '10', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave = @clave
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);
COMMIT TRANSACTION;
