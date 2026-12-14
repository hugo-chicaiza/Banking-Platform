SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57813,'Confirme la base destino de E6-13.',1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Cuentas.InteresDia)
    THROW 57813,'Conserve los datos de intereses; deshabilite el paso de cierre.',1;
DROP TABLE IF EXISTS Cuentas.InteresCapitalizacionDetalle;
DROP TABLE IF EXISTS Cuentas.InteresCapitalizacion;
DROP TABLE IF EXISTS Cuentas.InteresDevengado;
DROP TABLE IF EXISTS Cuentas.InteresDia;
-- Se conservan el parámetro y la configuración de catálogo compartida.
COMMIT TRANSACTION;
