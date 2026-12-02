SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57660, 'Confirme SeguridadDB para E9-06.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57660, 'Falta Auditoria.TipoEvento.', 1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.Codigo, v.Modulo, v.Severidad, 1
FROM (VALUES ('CRE_EXPEDIENTE_CONSULTADO', 'creditos', 'Sensible')) v(Codigo, Modulo, Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.Codigo
);
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_EXPEDIENTE_CONSULTADO'
      AND Modulo='creditos' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A'
)
    THROW 57660, 'El evento de expediente tiene una definicion incompatible.', 1;
COMMIT TRANSACTION;

SELECT CodigoEvento, Modulo, Severidad, EnTransaccion, Estado
FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_EXPEDIENTE_CONSULTADO';
