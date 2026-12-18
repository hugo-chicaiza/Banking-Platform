/* Reversa: quita el parametro de color institucional solo si nadie lo cambio desde la semilla. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57641,'Falta confirmar la base destino del parametro de apariencia.',1;
BEGIN TRANSACTION;
DECLARE @Id int=(SELECT IdParametro FROM Parametros.Parametro WHERE Clave='APARIENCIA_COLOR_TEMA');
IF @Id IS NOT NULL
BEGIN
    IF EXISTS(SELECT 1 FROM Parametros.ParametroValor WHERE IdParametro=@Id AND (CreadoPor IS NOT NULL OR IdSolicitud IS NOT NULL))
        THROW 57643,'El parametro tiene cambios posteriores; no se elimina.',1;
    DELETE FROM Parametros.ParametroValor WHERE IdParametro=@Id;
    DELETE FROM Parametros.Parametro WHERE IdParametro=@Id;
END
COMMIT TRANSACTION;
