SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57340, 'Falta confirmar la base destino de E7-07.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.ComprobanteImpresion (
        IdImpresion bigint IDENTITY CONSTRAINT PK_ComprobanteImpresion PRIMARY KEY,
        IdTransaccion bigint NOT NULL CONSTRAINT FK_ComprobanteImpresion_Transaccion
            REFERENCES Transacciones.Transaccion (IdTransaccion),
        Tipo varchar(12) NOT NULL CONSTRAINT CK_ComprobanteImpresion_Tipo
            CHECK (Tipo IN ('Original', 'Reimpresion')),
        ImpresoPor int NOT NULL,
        Fecha datetime2 NOT NULL CONSTRAINT DF_ComprobanteImpresion_Fecha
            DEFAULT (SYSUTCDATETIME())
    );
    CREATE INDEX IX_ComprobanteImpresion_Transaccion
        ON Transacciones.ComprobanteImpresion (IdTransaccion);
    CREATE UNIQUE INDEX UX_ComprobanteImpresion_Original
        ON Transacciones.ComprobanteImpresion (IdTransaccion) WHERE Tipo = 'Original';
END;
COMMIT;
