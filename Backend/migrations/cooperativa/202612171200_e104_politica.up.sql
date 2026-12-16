IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WHERE Clave='SEG_POLITICA_ROLES')
 INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible)
 VALUES ('SEG_POLITICA_ROLES','Seguridad','Politica global de roles E1-04','Texto',1);
IF NOT EXISTS(SELECT 1 FROM Parametros.Parametro WHERE Clave='SEG_POLITICA_ROLES' AND EsSensible=1 AND AdmiteAgencia=0 AND TipoDato='Texto' AND Estado='A')
 THROW 51000,'Definicion de politica incompatible',1;
