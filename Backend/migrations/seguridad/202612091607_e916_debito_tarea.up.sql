/* E9-16. Registro de la tarea inactiva y su auditor?a. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57994,'Confirme SeguridadDB para el debito automatico.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='CRE_DEBITO_AUTOMATICO')
    INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
    VALUES('CRE_DEBITO_AUTOMATICO',N'Debita ?ntegramente la cuota exigible de un cr?dito autorizado',
           'Creditos',N'Diaria antes de CRE_MORA',0,1440,'I');
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.Codigo,'creditos','Sensible',1
FROM (VALUES('CRE_DEBITO_AUTOMATICO'),('CRE_DEBITO_SIN_FONDOS'),('CRE_DEBITO_CONSENTIMIENTO')) v(Codigo)
WHERE NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.Codigo);
COMMIT TRANSACTION;
