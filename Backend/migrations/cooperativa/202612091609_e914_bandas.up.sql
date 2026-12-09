/* E9-14. Asiento mensual y atribuci?n al cr?dito de cada reclasificaci?n. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57996,'Confirme CooperativaDB para las bandas de cartera.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoMaduracionMes',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoMaduracionMes(
        IdMaduracion int IDENTITY PRIMARY KEY,
        Anio smallint NOT NULL CHECK(Anio>=1900),
        Mes tinyint NOT NULL CHECK(Mes BETWEEN 1 AND 12),
        IdAgencia char(3) NOT NULL,
        IdSubProducto int NOT NULL,
        IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
        IdAsiento int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
        CONSTRAINT UQ_E914_MaduracionMes UNIQUE(Anio,Mes,IdAgencia,IdSubProducto)
    );
    CREATE TABLE Credito.CreditoMaduracionDetalle(
        IdMaduracion int NOT NULL REFERENCES Credito.CreditoMaduracionMes(IdMaduracion),
        IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
        IdCuentaContable int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        Diferencia decimal(18,2) NOT NULL CHECK(Diferencia<>0),
        CONSTRAINT PK_E914_MaduracionDetalle PRIMARY KEY(IdMaduracion,IdCredito,IdCuentaContable)
    );
    CREATE INDEX IX_E914_MaduracionCredito ON Credito.CreditoMaduracionDetalle(IdCredito,IdMaduracion);
END;
COMMIT TRANSACTION;
