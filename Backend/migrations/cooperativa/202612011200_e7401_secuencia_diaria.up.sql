IF OBJECT_ID(N'Transacciones.SecuenciaDiaria', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.SecuenciaDiaria (
        FechaSistema date NOT NULL,
        UltimoNumero int NOT NULL,
        CONSTRAINT PK_SecuenciaDiaria PRIMARY KEY (FechaSistema),
        CONSTRAINT CK_SecuenciaDiaria_Numero CHECK (UltimoNumero BETWEEN 1 AND 999999)
    );
END;
