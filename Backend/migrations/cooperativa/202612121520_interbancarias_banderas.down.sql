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
IF @Cantidad<>0
BEGIN
    IF @Cantidad<>2 OR EXISTS (
        SELECT 1 FROM Parametros.Parametro p JOIN @Ids i ON i.IdParametro=p.IdParametro
        WHERE p.Modulo<>'Interbancarias' OR p.TipoDato<>'Booleano' OR p.EsSensible<>1 OR p.AdmiteAgencia<>1 OR p.Estado<>'A'
        OR (SELECT COUNT_BIG(*) FROM Parametros.ParametroValor v WITH (UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro)<>1
        OR NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro AND v.IdAgencia IS NULL
            AND v.Valor='false' AND v.VigenciaDesde='20260101' AND v.VigenciaHasta IS NULL
            AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL AND v.Estado='A'))
        THROW 58213, N'Las banderas tienen configuración o historial que debe preservarse.', 1;
    -- E0-08 puede tener un alta pendiente aún sin fila en CooperativaDB.
    IF OBJECT_ID(N'Transacciones.InterbancariaTrabajo', N'U') IS NOT NULL
       OR COALESCE(CONVERT(varchar(20),SESSION_CONTEXT(N'tib_retiro_banderas')),'')<>'VERIFICADO'
        THROW 58213, N'Primero verifique SeguridadDB y retire el esquema interbancario vacío.', 1;
    DELETE v FROM Parametros.ParametroValor v JOIN @Ids i ON i.IdParametro=v.IdParametro;
    DELETE p FROM Parametros.Parametro p JOIN @Ids i ON i.IdParametro=p.IdParametro;
END;
COMMIT TRANSACTION;
