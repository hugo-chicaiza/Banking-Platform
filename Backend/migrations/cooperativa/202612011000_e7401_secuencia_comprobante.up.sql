IF OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.SecuenciaComprobante (
        IdAgencia varchar(3) NOT NULL,
        IdCanal int NOT NULL,
        UltimoNumero bigint NOT NULL,
        CONSTRAINT PK_SecuenciaComprobante PRIMARY KEY (IdAgencia, IdCanal),
        CONSTRAINT CK_SecuenciaComprobante_Numero CHECK (UltimoNumero BETWEEN 0 AND 9999999)
    );
END;
