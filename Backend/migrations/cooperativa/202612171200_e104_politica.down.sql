IF EXISTS(SELECT 1 FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro WHERE p.Clave='SEG_POLITICA_ROLES')
 THROW 51000,'Existe historial institucional',1;
DELETE Parametros.Parametro WHERE Clave='SEG_POLITICA_ROLES';
