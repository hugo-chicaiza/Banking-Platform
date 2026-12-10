/* E9-16 #423. Consentimiento expreso y parámetro del débito parcial del DEMO. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57995,'Confirme CooperativaDB para el debito parcial.',1;
IF OBJECT_ID(N'Credito.CreditoDebitoConsentimiento',N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoDebitoIntento',N'U') IS NULL
    THROW 57995,'Aplique primero la migracion 202612091606.',1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoDebitoConsentimiento',N'AdmiteParcial') IS NULL
    ALTER TABLE Credito.CreditoDebitoConsentimiento ADD AdmiteParcial bit NOT NULL
        CONSTRAINT DF_E916_AdmiteParcial DEFAULT(0);

IF OBJECT_ID(N'Credito.CK_E916_AdmiteParcial',N'C') IS NULL
    EXEC(N'ALTER TABLE Credito.CreditoDebitoConsentimiento WITH CHECK
           ADD CONSTRAINT CK_E916_AdmiteParcial CHECK (AdmiteParcial=0 OR Autorizado=1);');

DECLARE @clave varchar(60)='CRE_DEBITO_AUTOMATICO_PARCIAL';
IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WITH(UPDLOCK,HOLDLOCK) WHERE Clave=@clave)
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible,AdmiteAgencia)
    VALUES(@clave,'Creditos',N'Permitir débito parcial cuando el contrato lo autoriza','Booleano',1,0);

IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave=@clave
               AND TipoDato='Booleano' AND EsSensible=1 AND AdmiteAgencia=0)
    THROW 57995,'El parametro existente no cumple el contrato esperado.',1;

INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'true','20260101',NULL
FROM Parametros.Parametro p
WHERE p.Clave=@clave
AND NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH(UPDLOCK,HOLDLOCK)
               WHERE v.IdParametro=p.IdParametro);

COMMIT TRANSACTION;
