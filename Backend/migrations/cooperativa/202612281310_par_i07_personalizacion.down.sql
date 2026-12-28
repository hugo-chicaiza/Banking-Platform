-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Parametros.CampoAdicional', N'U') IS NOT NULL
BEGIN
    -- El bloqueo de esquema se conserva hasta validar y retirar las tablas o hacer rollback.
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
        DROP FILTER PREDICATE ON Parametros.CampoAdicional,
        DROP BLOCK PREDICATE ON Parametros.CampoAdicional,
        DROP FILTER PREDICATE ON Parametros.CampoRol,
        DROP BLOCK PREDICATE ON Parametros.CampoRol,
        DROP FILTER PREDICATE ON Parametros.CampoValor,
        DROP BLOCK PREDICATE ON Parametros.CampoValor,
        DROP FILTER PREDICATE ON Parametros.Etiqueta,
        DROP BLOCK PREDICATE ON Parametros.Etiqueta,
        DROP FILTER PREDICATE ON Parametros.Ayuda,
        DROP BLOCK PREDICATE ON Parametros.Ayuda,
        DROP FILTER PREDICATE ON Parametros.DisenoComprobante,
        DROP BLOCK PREDICATE ON Parametros.DisenoComprobante;');
    IF EXISTS (SELECT 1 FROM Parametros.CampoAdicional)
        OR EXISTS (SELECT 1 FROM Parametros.CampoRol)
        OR EXISTS (SELECT 1 FROM Parametros.CampoValor)
        OR EXISTS (SELECT 1 FROM Parametros.Etiqueta)
        OR EXISTS (SELECT 1 FROM Parametros.Ayuda)
        OR EXISTS (SELECT 1 FROM Parametros.DisenoComprobante)
        THROW 57952, N'Hay configuraciones de personalizacion. La reversión eliminaría datos.', 1;

    DROP TABLE Parametros.CampoValor, Parametros.CampoRol;
    DROP TABLE Parametros.CampoAdicional, Parametros.Etiqueta, Parametros.Ayuda, Parametros.DisenoComprobante;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
