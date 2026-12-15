SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58210, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL OR OBJECT_ID(N'Parametros.ParametroValor', N'U') IS NULL
    THROW 58211, N'Falta el catálogo de E0-09.', 1;
DECLARE @Claves table (Clave varchar(60) COLLATE Latin1_General_100_BIN2 PRIMARY KEY);
INSERT @Claves VALUES ('FUNCION_INTERBANCARIA_SALIDA'), ('FUNCION_INTERBANCARIA_RECEPCION');
DECLARE @Ids table (IdParametro int PRIMARY KEY);
DECLARE @Cantidad int;
INSERT @Ids SELECT p.IdParametro FROM Parametros.Parametro p WITH (UPDLOCK,HOLDLOCK)
    JOIN @Claves c ON c.Clave=p.Clave COLLATE Latin1_General_100_BIN2;
SET @Cantidad=@@ROWCOUNT;
IF @Cantidad=0
BEGIN
    INSERT Parametros.Parametro(Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
        OUTPUT inserted.IdParametro INTO @Ids
        SELECT Clave, 'Interbancarias', N'Operaciones interbancarias por agencia', 'Booleano', 1, 1 FROM @Claves;
    INSERT Parametros.ParametroValor(IdParametro, Valor, VigenciaDesde, CreadoPor)
        SELECT IdParametro, 'false', '20260101', NULL FROM @Ids;
END
ELSE IF @Cantidad<>2 OR EXISTS (
    SELECT 1 FROM Parametros.Parametro p JOIN @Ids i ON i.IdParametro=p.IdParametro
    WHERE p.Modulo<>'Interbancarias' OR p.TipoDato<>'Booleano' OR p.EsSensible<>1 OR p.AdmiteAgencia<>1 OR p.Estado<>'A'
    OR NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro
        AND v.IdAgencia IS NULL AND v.VigenciaDesde='20260101' AND v.Valor='false' AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL))
    THROW 58211, N'Banderas interbancarias incompatibles o incompletas.', 1;
COMMIT TRANSACTION;
