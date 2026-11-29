SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57790,'Confirme la base cooperativa.',1;

BEGIN TRANSACTION;
IF OBJECT_ID('Clientes.SeguimientoTarea','U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Clientes.SeguimientoTarea)
        THROW 57790,'Desactive las tareas y preserve el historial antes de revertir.',1;
    DROP TABLE Clientes.SeguimientoTarea;
END;
COMMIT TRANSACTION;
