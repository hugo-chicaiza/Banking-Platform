SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57898, N'Confirme la base destino del detalle de efectivo E7-08.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U') IS NULL
BEGIN
    CREATE TABLE Caja.MovimientoCajaDenominacion (
        IdMovimientoCaja bigint NOT NULL,
        IdDenominacion int NOT NULL,
        Cantidad int NOT NULL,
        CONSTRAINT PK_MovimientoCajaDenominacion PRIMARY KEY (IdMovimientoCaja,IdDenominacion),
        CONSTRAINT FK_MovimientoCajaDenominacion_Movimiento FOREIGN KEY (IdMovimientoCaja)
            REFERENCES Caja.MovimientosCaja (IdMovimientoCaja),
        CONSTRAINT FK_MovimientoCajaDenominacion_Denominacion FOREIGN KEY (IdDenominacion)
            REFERENCES Catalogo.Denominacion (IdDenominacion),
        CONSTRAINT CK_MovimientoCajaDenominacion_Cantidad CHECK (Cantidad>0)
    );
END;

EXEC sys.sp_executesql N'
CREATE OR ALTER TRIGGER Caja.trg_MovimientoCajaDenominacion_Inmutable
ON Caja.MovimientoCajaDenominacion AFTER UPDATE,DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 57898, N''El desglose de un movimiento de Caja es inmutable.'', 1;
END;';

COMMIT TRANSACTION;
