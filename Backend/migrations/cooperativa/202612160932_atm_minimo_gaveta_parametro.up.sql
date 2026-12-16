/* E10-02 · Parámetro del umbral de efectivo bajo por gaveta (CooperativaDB), en % de la
   capacidad, por agencia o institucional. Valor inicial 20. Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57634,'Falta confirmar la base destino del parametro de gaveta.',1;
IF OBJECT_ID(N'Parametros.Parametro',N'U') IS NULL OR OBJECT_ID(N'Parametros.ParametroValor',N'U') IS NULL
 THROW 57635,'Falta el catalogo de parametros (E0-09).',1;
BEGIN TRANSACTION;
INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible,AdmiteAgencia)
SELECT 'ATM_MINIMO_GAVETA_PCT','ATM',N'Porcentaje de la capacidad por debajo del cual una gaveta pide reabastecimiento','Entero','%',0,100,0,1
WHERE NOT EXISTS(SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK) WHERE p.Clave='ATM_MINIMO_GAVETA_PCT');
INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'20','20260101',NULL FROM Parametros.Parametro p
WHERE p.Clave='ATM_MINIMO_GAVETA_PCT'
  AND NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH(UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
