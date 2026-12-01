SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57441, 'Confirme la base destino de E7-01.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.ReintentoVentanilla', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.ReintentoVentanilla (
        IdTransaccion bigint NOT NULL CONSTRAINT PK_ReintentoVentanilla PRIMARY KEY,
        Huella binary(32) NOT NULL,
        Comprobante nvarchar(max) NOT NULL,
        CONSTRAINT FK_ReintentoVentanilla_Transaccion
            FOREIGN KEY (IdTransaccion) REFERENCES Transacciones.Transaccion (IdTransaccion),
        CONSTRAINT CK_ReintentoVentanilla_Comprobante CHECK (ISJSON(Comprobante)=1)
    );
END;
COMMIT;
