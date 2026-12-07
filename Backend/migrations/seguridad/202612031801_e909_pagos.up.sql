SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57691, 'Confirme SeguridadDB para auditoría de E9-09.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57691, 'Falta Auditoria.TipoEvento.', 1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.CodigoEvento,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_PAGO', 'creditos', 'Sensible'),
             ('CRE_CERTIFICADO_CANCELACION', 'creditos', 'Sensible')) v(CodigoEvento,Modulo,Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.CodigoEvento
);
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CRE_PAGO','CRE_CERTIFICADO_CANCELACION')
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57691, 'Los eventos de auditoría de E9-09 tienen una definición incompatible.', 1;
COMMIT TRANSACTION;
GO
