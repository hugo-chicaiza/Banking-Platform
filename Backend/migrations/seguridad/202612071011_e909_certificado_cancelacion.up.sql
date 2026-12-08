SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57751, 'Confirme SeguridadDB para el certificado E9-09.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57751, 'Falta Auditoria.TipoEvento.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.CodigoEvento,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_CERTIFICADO_CANCELACION', 'creditos', 'Sensible')) v(CodigoEvento,Modulo,Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.CodigoEvento
);
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento='CRE_CERTIFICADO_CANCELACION'
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57751, 'La auditoría del certificado E9-09 tiene una definición incompatible.', 1;
COMMIT TRANSACTION;
