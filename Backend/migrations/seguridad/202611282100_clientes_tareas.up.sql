SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57790,'Confirme la base seguridad.',1;

BEGIN TRANSACTION;
INSERT Sistema.Tarea (Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
SELECT v.Codigo,v.Descripcion,'Clientes',N'Diaria con fecha de Ecuador',1,1440,'I'
FROM (VALUES ('CLI_VENCER_DOCUMENTOS',N'Revisa documentos de identidad vencidos'),
             ('CLI_RIESGO_POR_VENCER',N'Revisa las fechas de evaluación de riesgo'),
             ('CLI_MAYORIA_EDAD',N'Registra clientes que alcanzan la mayoría de edad')) v(Codigo,Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea t WITH (UPDLOCK,HOLDLOCK) WHERE t.Codigo=v.Codigo);

INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.CodigoEvento,'clientes','Sensible',0
FROM (VALUES ('CLI_DOCUMENTO_VENCIDO'),('CLI_RIESGO_POR_VENCER'),
             ('CLI_RIESGO_VENCIDO'),('CLI_MAYORIA_EDAD')) v(CodigoEvento)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK,HOLDLOCK)
                  WHERE t.CodigoEvento=v.CodigoEvento);
COMMIT TRANSACTION;
