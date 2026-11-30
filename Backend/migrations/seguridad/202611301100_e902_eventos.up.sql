SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57622, 'Confirme la base de seguridad para E9-02.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57622, 'Falta el catalogo de eventos.', 1;
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento='CRE_SITUACION')
    INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES ('CRE_SITUACION', 'creditos', 'Sensible', 1);
IF NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento='CRE_DATO_FINANCIERO_LEIDO')
    INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
    VALUES ('CRE_DATO_FINANCIERO_LEIDO', 'creditos', 'Sensible', 1);
IF (SELECT COUNT(*) FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CRE_SITUACION','CRE_DATO_FINANCIERO_LEIDO')
      AND Modulo='creditos' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A') <> 2
    THROW 57622, 'Los eventos E9-02 existen con otra definicion.', 1;
COMMIT TRANSACTION;
