-- multientidad: por-entidad
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57952,'Base no confirmada.',1;
DECLARE @e smallint=TRY_CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));
IF @e IS NULL THROW 57953,'Falta la entidad.',1;
BEGIN TRANSACTION;
DECLARE @id int=(SELECT IdParametro FROM Parametros.Parametro WITH(UPDLOCK,HOLDLOCK)
 WHERE Clave='SEG_INTENTOS_MAX' AND Estado='A' AND TipoDato='Entero'
 AND EsSensible=1 AND AdmiteAgencia=0 AND ValorMinimo=1 AND ValorMaximo IN (3,6));
IF @id IS NULL THROW 57954,'Revise SEG_INTENTOS_MAX.',1;
UPDATE Parametros.ParametroValor SET Valor=N'3'
 WHERE IdEntidad=@e AND IdParametro=@id AND Estado='A'
 AND (VigenciaHasta IS NULL OR VigenciaHasta>=CONVERT(date,DATEADD(hour,-5,SYSUTCDATETIME())))
 AND TRY_CONVERT(int,Valor)>3;
UPDATE Parametros.Parametro SET ValorMaximo=3 WHERE IdParametro=@id AND ValorMaximo>3;
COMMIT;
