-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Confirme CooperativaDB.',1;
BEGIN TRANSACTION;
DECLARE @politicas TABLE(Clave varchar(60) COLLATE Latin1_General_100_BIN2, Descripcion nvarchar(250) COLLATE DATABASE_DEFAULT, Unidad varchar(15) COLLATE DATABASE_DEFAULT, Minimo int, Maximo int);
INSERT @politicas VALUES
 ('SEG_INTENTOS_MAX',N'Intentos fallidos del personal antes de bloquear','intentos',1,6),
 ('SEG_BLOQUEO_MIN',N'Duración del bloqueo temporal del personal','min',30,32767),
 ('SEG_DESUSO_DIAS',N'Días sin uso para inactivar personal','dias',1,90);
INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible,AdmiteAgencia)
SELECT s.Clave,'Seguridad',s.Descripcion,'Entero',s.Unidad,s.Minimo,s.Maximo,1,0
FROM @politicas s WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK) WHERE p.Clave=s.Clave);
IF (SELECT COUNT(*) FROM Parametros.Parametro p JOIN @politicas s ON p.Clave=s.Clave
 WHERE p.EsSensible=1 AND p.AdmiteAgencia=0 AND p.TipoDato='Entero' AND p.Estado='A'
 AND p.ValorMinimo=s.Minimo AND p.ValorMaximo=s.Maximo)<>3
 THROW 57951,'Revise las definiciones de personal existentes.',1;
IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WHERE Clave='SES_INACTIVIDAD_MIN' AND EsSensible=1 AND AdmiteAgencia=0 AND TipoDato='Entero' AND Estado='A')
 THROW 57951,'Falta la definición sensible de inactividad E0-09.',1;
COMMIT;
