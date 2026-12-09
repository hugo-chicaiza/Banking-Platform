/* E9-16. El d?bito autom?tico requiere consentimiento expl?cito en el cr?dito. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57993,'Confirme CooperativaDB para el debito automatico.',1;
IF COL_LENGTH(N'Credito.Credito',N'DebitoAutomatico') IS NULL
    THROW 57993,'Falta el indicador contractual de debito automatico.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoDebitoIntento',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoDebitoIntento (
        IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
        FechaContable date NOT NULL REFERENCES Contabilidad.FechaContable(Fecha),
        IdCuota bigint NOT NULL REFERENCES Credito.CreditoCuota(IdCuota),
        Monto decimal(18,2) NOT NULL CHECK(Monto>0),
        IdTransaccion bigint NULL REFERENCES Transacciones.Transaccion(IdTransaccion),
        CONSTRAINT PK_E916_DebitoIntento PRIMARY KEY(IdCredito,FechaContable)
    );
    CREATE UNIQUE INDEX UX_E916_DebitoIntento_Transaccion
        ON Credito.CreditoDebitoIntento(IdTransaccion) WHERE IdTransaccion IS NOT NULL;
END;
IF OBJECT_ID(N'Credito.CreditoDebitoConsentimiento',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoDebitoConsentimiento (
        IdConsentimiento bigint IDENTITY PRIMARY KEY,
        IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
        IdSolicitud bigint NOT NULL REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        IdCuenta int NOT NULL REFERENCES Cuentas.Cuenta(IdCuenta),
        Autorizado bit NOT NULL,
        VersionPlan smallint NULL,
        Tipo varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS NULL,
        RegistradoPor int NOT NULL,
        FechaUTC datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_E916_ConsentimientoFirma FOREIGN KEY(IdSolicitud,VersionPlan,Tipo)
            REFERENCES Credito.CreditoFirmaSolicitud(IdSolicitud,VersionPlan,Tipo),
        CONSTRAINT CK_E916_ConsentimientoFirma CHECK(
            (Autorizado=1 AND VersionPlan IS NOT NULL AND Tipo='CONTRATO' AND Tipo IS NOT NULL)
            OR (Autorizado=0 AND VersionPlan IS NULL AND Tipo IS NULL))
    );
    CREATE INDEX IX_E916_ConsentimientoCredito
        ON Credito.CreditoDebitoConsentimiento(IdCredito,IdConsentimiento DESC)
        INCLUDE (Autorizado,IdCuenta);
END;
COMMIT TRANSACTION;
