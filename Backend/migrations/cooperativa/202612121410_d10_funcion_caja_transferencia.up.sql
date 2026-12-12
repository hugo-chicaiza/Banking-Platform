/* D10 · Bandera FUNCION_CAJA_TRANSFERENCIA de la transferencia interna en ventanilla (E7-11).
   - Sensible (EsSensible=1): cada cambio pasa por la cola PAR-EDITAR (E0-08).
   - Por agencia (AdmiteAgencia=1): el backend la consulta en la agencia de origen (la
     jornada del cajero que transfiere), nunca en la de la cuenta destinataria.
   - Se crea APAGADA: un unico valor global 'false' desde 2026-01-01, como las demas
     banderas de ventanilla. Crearla no habilita nada.
   - Sin esta clave el backend responde 404 FUNCION_NO_DISPONIBLE a toda transferencia
     (falla cerrado).
   - Si la clave ya existe con otras propiedades se detiene (57237) sin sobrescribirla.
   Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57236, N'Confirme la base destino de D10 (bandera de transferencias).', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
   OR OBJECT_ID(N'Parametros.ParametroValor', N'U') IS NULL
    THROW 57236, N'Falta el catalogo de parametros de E0-09.', 1;

DECLARE @Clave varchar(60) = 'FUNCION_CAJA_TRANSFERENCIA';
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK) WHERE Clave = @Clave)
    INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
    VALUES (@Clave, 'Caja', N'Transferencia interna en ventanilla (E7-11)', 'Booleano', 1, 1);

IF NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro
    WHERE Clave = @Clave AND Modulo = 'Caja' AND TipoDato = 'Booleano'
      AND EsSensible = 1 AND AdmiteAgencia = 1 AND Estado = 'A')
    THROW 57237, N'FUNCION_CAJA_TRANSFERENCIA ya existe con otras propiedades: revisela antes.', 1;

INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, 'false', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave = @Clave
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);
COMMIT TRANSACTION;
