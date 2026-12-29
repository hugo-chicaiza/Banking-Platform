-- multientidad: una-vez
/* NOT-I01.1 (#836) · Retira las tablas de avisos solo si no guardan evidencia. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRANSACTION;
-- Sin la política se ven las filas de todas las entidades; si hay alguna, todo se revierte.
DROP SECURITY POLICY IF EXISTS Aislamiento.Entidad_Notificaciones;
-- El IF va anidado: en una sola condición SQL Server exige que la tabla exista.
IF OBJECT_ID(N'Notificaciones.Envio', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Notificaciones.Envio WITH (TABLOCKX, HOLDLOCK))
        THROW 57952, N'No se pueden descartar avisos registrados.', 1;
IF OBJECT_ID(N'Notificaciones.OrdenCanal', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Notificaciones.OrdenCanal WITH (TABLOCKX, HOLDLOCK))
        THROW 57952, N'No se puede descartar el orden de canales registrado.', 1;
DROP TABLE IF EXISTS Notificaciones.Aplazamiento;
DROP TABLE IF EXISTS Notificaciones.Intento;
DROP TABLE IF EXISTS Notificaciones.OrdenCanal;
DROP TABLE IF EXISTS Notificaciones.Envio;
IF SCHEMA_ID(N'Notificaciones') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.objects WHERE schema_id = SCHEMA_ID(N'Notificaciones'))
    EXEC(N'DROP SCHEMA Notificaciones;');
DELETE p FROM Parametros.Parametro AS p
WHERE p.Clave IN ('NOT_REINTENTOS_POR_CANAL', 'NOT_SIMULADOR_APP_DISPONIBLE', 'NOT_SIMULADOR_SMS_DISPONIBLE',
                  'NOT_SIMULADOR_CORREO_DISPONIBLE', 'NOT_SIMULADOR_WHATSAPP_DISPONIBLE')
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor AS v WHERE v.IdParametro = p.IdParametro);
COMMIT TRANSACTION;
