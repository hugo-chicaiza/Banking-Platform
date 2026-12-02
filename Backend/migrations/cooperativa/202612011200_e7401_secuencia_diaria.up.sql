SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57447, 'Confirme la base destino de la secuencia diaria de E7-01.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.SecuenciaDiaria', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.SecuenciaDiaria (
        FechaSistema date NOT NULL,
        UltimoNumero int NOT NULL,
        CONSTRAINT PK_SecuenciaDiaria PRIMARY KEY (FechaSistema),
        CONSTRAINT CK_SecuenciaDiaria_Numero CHECK (UltimoNumero BETWEEN 1 AND 999999)
    );
END;
COMMIT;
