SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57898, N'Confirme la base destino del inventario E7-08.', 1;

IF OBJECT_ID(N'Caja.InventarioJornada',N'U') IS NULL
    CREATE TABLE Caja.InventarioJornada (
        IdJornadaCaja int NOT NULL PRIMARY KEY REFERENCES Caja.JornadasCaja(IdJornadaCaja),
        IdDotacionInicial int NOT NULL UNIQUE REFERENCES Caja.DotacionesCaja(IdDotacionCaja),
        ConteoConfirmado nvarchar(max) NULL,
        CONSTRAINT CK_InventarioJornada_Conteo CHECK (ConteoConfirmado IS NULL OR ISJSON(ConteoConfirmado)=1)
    );
