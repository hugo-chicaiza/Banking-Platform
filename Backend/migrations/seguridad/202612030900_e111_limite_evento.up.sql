/* E1-11 (#368) · Evento PAR_LIMITE_REGISTRADO (alta o cambio de un límite operativo).
   Separada de 202611301630_parametros_e111: PAR_FERIADO_EDITADO ya lo registra develop
   (202612021100_parametros_feriado_evento, #619) y aquí no se toca. Misma definición que la
   migración original: módulo parametros, Sensible, en la transacción del cambio. Idempotente. */
-- Transacción previa: se rechaza sin tocarla (XACT_ABORT apagado para que THROW no la revierta).
-- El ejecutor E0-01 abre la suya (pyodbc sin autocommit): aplicar con sqlcmd/SSMS en autocommit.
SET XACT_ABORT OFF;
IF @@TRANCOUNT <> 0
    THROW 57719, N'Ejecute la migración sin una transacción previa.', 1;
SET XACT_ABORT ON;
SET NOCOUNT ON;
-- Base destino: confirmada en SESSION_CONTEXT y con el nombre de la base institucional. Un
-- laboratorio local (no Azure, nombre con _Lab) exige además autorización explícita:
-- EXEC sys.sp_set_session_context N'migration_lab_database', <nombre del laboratorio>.
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57715, N'Confirme SeguridadDB antes de registrar el evento de límites.', 1;
IF DB_NAME() <> N'SeguridadDB'
   AND NOT (COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')), N'') = DB_NAME()
            AND DB_NAME() LIKE N'%[_]Lab%'
            AND CONVERT(int, SERVERPROPERTY('EngineEdition')) NOT IN (5, 8))
    THROW 57718, N'Solo SeguridadDB o un laboratorio local autorizado explícitamente.', 1;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoEvento = 'PAR_LIMITE_REGISTRADO')
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('PAR_LIMITE_REGISTRADO', 'parametros', 'Sensible', 1);
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento
               WHERE CodigoEvento = 'PAR_LIMITE_REGISTRADO' AND Modulo = 'parametros'
                 AND Severidad = 'Sensible' AND EnTransaccion = 1)
    THROW 57716, N'PAR_LIMITE_REGISTRADO existe con otra definición.', 1;
COMMIT;
