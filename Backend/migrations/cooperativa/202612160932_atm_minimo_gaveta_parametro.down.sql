/* Reversa: quita el parámetro y sus valores solo si nadie lo cambió desde la semilla. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57634,'Falta confirmar la base destino del parametro de gaveta.',1;
BEGIN TRANSACTION;
DECLARE @Id int=(SELECT IdParametro FROM Parametros.Parametro WHERE Clave='ATM_MINIMO_GAVETA_PCT');
IF @Id IS NOT NULL
BEGIN
    IF EXISTS(SELECT 1 FROM Parametros.ParametroValor WHERE IdParametro=@Id AND (CreadoPor IS NOT NULL OR IdSolicitud IS NOT NULL))
        THROW 57636,'El parametro tiene cambios posteriores; no se elimina.',1;
    DELETE FROM Parametros.ParametroValor WHERE IdParametro=@Id;
    DELETE FROM Parametros.Parametro WHERE IdParametro=@Id;
END
COMMIT TRANSACTION;
