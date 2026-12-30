-- multientidad: una-vez
SET XACT_ABORT ON;
IF DB_NAME()=N'SeguridadDB' AND SESSION_CONTEXT(N'migration_database') IS NULL
    EXEC sys.sp_set_session_context N'migration_database', N'SeguridadDB';
IF ISNULL(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme el destino de la migración.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57950, N'Falta el catálogo de auditoría.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT x.Codigo, x.Modulo, x.Severidad, x.EnTransaccion
FROM (VALUES ('CLI_CONSENTIMIENTO_OTORGADO', 'clientes', 'Sensible', 1),
             ('CLI_CONSENTIMIENTO_REVOCADO', 'clientes', 'Sensible', 1),
             ('CLI_CONSULTA_SIMULADA', 'clientes', 'Sensible', 1))
AS x(Codigo, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento=x.Codigo
);
IF (SELECT COUNT(*) FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CLI_CONSENTIMIENTO_OTORGADO','CLI_CONSENTIMIENTO_REVOCADO',
                           'CLI_CONSULTA_SIMULADA')
      AND Modulo='clientes' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A')<>3
    THROW 57950, N'Los eventos de Clientes tienen una definición incompatible.', 1;
COMMIT TRANSACTION;
