/* E4-08 (#386) · Parámetro CON_INICIO_SIN_APERTURA (CooperativaDB): el contador confirma
   que la cooperativa empieza desde cero, sin asiento de apertura. Nace sin valor, es decir,
   sin confirmar; el valor lo guarda POST /contabilidad/apertura/confirmacion. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57919, 'Falta confirmar la base destino del inicio sin apertura.', 1;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
    THROW 57919, 'Falta el catalogo de parametros (E0-09).', 1;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento
               WHERE Codigo = 'MANUAL_APERTURA' AND EsManual = 1 AND Estado = 'A')
    THROW 57919, 'Falta el tipo de asiento MANUAL_APERTURA activo.', 1;

BEGIN TRANSACTION;
INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
SELECT 'CON_INICIO_SIN_APERTURA', 'Contabilidad',
       N'La cooperativa empieza desde cero, sin asiento de apertura', 'Booleano', 1, 0
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK)
    WHERE Clave = 'CON_INICIO_SIN_APERTURA'
);
COMMIT TRANSACTION;
