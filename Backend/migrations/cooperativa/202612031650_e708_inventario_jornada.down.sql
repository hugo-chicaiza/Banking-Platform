SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57898, N'Confirme la base destino del inventario E7-08.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Caja.InventarioJornada',N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Caja.InventarioJornada WITH (UPDLOCK,HOLDLOCK))
        THROW 57898, N'Existen jornadas con inventario confirmado.', 1;
    DROP TABLE Caja.InventarioJornada;
END;
COMMIT TRANSACTION;
