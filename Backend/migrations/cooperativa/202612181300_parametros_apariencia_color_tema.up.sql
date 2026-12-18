/* Color institucional de la plataforma (CooperativaDB). Valor por defecto #660C6B. Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57641,'Falta confirmar la base destino del parametro de apariencia.',1;
IF OBJECT_ID(N'Parametros.Parametro',N'U') IS NULL OR OBJECT_ID(N'Parametros.ParametroValor',N'U') IS NULL
 THROW 57642,'Falta el catalogo de parametros (E0-09).',1;
BEGIN TRANSACTION;
INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible,AdmiteAgencia)
SELECT 'APARIENCIA_COLOR_TEMA','Apariencia',N'Color institucional principal de la plataforma en formato hexadecimal (#RRGGBB)','Texto',0,0
WHERE NOT EXISTS(SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK) WHERE p.Clave='APARIENCIA_COLOR_TEMA');
INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'#660C6B','20260101',NULL FROM Parametros.Parametro p
WHERE p.Clave='APARIENCIA_COLOR_TEMA'
  AND NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH(UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
