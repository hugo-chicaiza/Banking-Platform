SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57898, N'Confirme la base destino del detalle de efectivo E7-08.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Caja.MovimientoCajaDenominacion WITH (UPDLOCK,HOLDLOCK))
        THROW 57898, N'El inventario contiene evidencia física y no puede eliminarse.', 1;

    DROP TABLE Caja.MovimientoCajaDenominacion;
END;

COMMIT TRANSACTION;
