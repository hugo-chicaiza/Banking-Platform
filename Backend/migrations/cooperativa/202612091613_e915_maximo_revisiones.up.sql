/* E9-15 #71. Límite configurable del DEMO; dos revisiones por defecto según la historia. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme la base destino para E9-15.',1;
BEGIN TRANSACTION;
DECLARE @clave varchar(60)='CRE_MAX_REFINANCIACIONES';
IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WITH(UPDLOCK,HOLDLOCK) WHERE Clave=@clave)
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,ValorMinimo,EsSensible,AdmiteAgencia)
    VALUES(@clave,'Creditos',N'Máximo de revisiones aplicadas por crédito','Entero',0,1,0);

INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'2','20260101',NULL
FROM Parametros.Parametro p
WHERE p.Clave=@clave
  AND NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH(UPDLOCK,HOLDLOCK)
                 WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
