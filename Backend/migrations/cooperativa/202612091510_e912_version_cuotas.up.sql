/* E9-12 #37. Conserva cuotas reemplazadas, su historial de pagos y su vigencia. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57983, 'Confirme CooperativaDB para la vigencia de cuotas E9-12.', 1;
IF OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuota',N'IdCredito') IS NULL
   OR OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57983, 'Falta el esquema de cuotas y planes documentales de E9.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Credito.CreditoCuota',N'VigenteDesde') IS NULL
        ALTER TABLE Credito.CreditoCuota ADD VigenteDesde date NULL;
    IF COL_LENGTH(N'Credito.CreditoCuota',N'ReemplazadaDesde') IS NULL
        ALTER TABLE Credito.CreditoCuota ADD ReemplazadaDesde date NULL;
    IF COL_LENGTH(N'Credito.CreditoCuota',N'InteresDevengadoAlInicio') IS NULL
        ALTER TABLE Credito.CreditoCuota ADD InteresDevengadoAlInicio decimal(18,2) NULL;
    IF OBJECT_ID(N'Credito.CK_E912_Cuota_Vigencia',N'C') IS NULL
        EXEC(N'ALTER TABLE Credito.CreditoCuota WITH CHECK ADD CONSTRAINT CK_E912_Cuota_Vigencia
            CHECK (ReemplazadaDesde IS NULL OR VigenteDesde IS NULL OR ReemplazadaDesde>=VigenteDesde);');
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuota')
                   AND name=N'UX_E912_Cuota_SolicitudNumeroVigente')
        EXEC(N'CREATE UNIQUE INDEX UX_E912_Cuota_SolicitudNumeroVigente
            ON Credito.CreditoCuota(IdSolicitud,Numero) WHERE ReemplazadaDesde IS NULL;');
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuota')
                   AND name=N'UX_E912_Cuota_CreditoNumeroVigente')
        EXEC(N'CREATE UNIQUE INDEX UX_E912_Cuota_CreditoNumeroVigente
            ON Credito.CreditoCuota(IdCredito,Numero) WHERE IdCredito IS NOT NULL AND ReemplazadaDesde IS NULL;');
    IF OBJECT_ID(N'Credito.UQ_CreditoCuota',N'UQ') IS NOT NULL
        ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT UQ_CreditoCuota;
    IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuota')
               AND name=N'UX_E908_Cuota_CreditoNumero')
        DROP INDEX UX_E908_Cuota_CreditoNumero ON Credito.CreditoCuota;

    IF OBJECT_ID(N'Credito.CreditoAbonoPlan',N'U') IS NULL
        CREATE TABLE Credito.CreditoAbonoPlan (
            IdTransaccion bigint NOT NULL PRIMARY KEY REFERENCES Transacciones.Transaccion(IdTransaccion),
            IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
            IdSolicitud bigint NOT NULL,
            VersionPlan smallint NOT NULL,
            VersionAnterior smallint NOT NULL,
            VigenteDesde date NOT NULL,
            ReversadoDesde date NULL,
            Modalidad varchar(20) NOT NULL CHECK (Modalidad IN ('ReducirCuota','ReducirPlazo')),
            Motivo nvarchar(250) NOT NULL,
            CONSTRAINT FK_E912_AbonoPlan_Documento FOREIGN KEY (IdSolicitud,VersionPlan)
                REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
            CONSTRAINT UQ_E912_AbonoPlan_Version UNIQUE(IdSolicitud,VersionPlan)
        );
    IF OBJECT_ID(N'Credito.CreditoAbonoCuotaAnterior',N'U') IS NULL
        CREATE TABLE Credito.CreditoAbonoCuotaAnterior (
            IdTransaccion bigint NOT NULL REFERENCES Credito.CreditoAbonoPlan(IdTransaccion),
            IdCuota bigint NOT NULL REFERENCES Credito.CreditoCuota(IdCuota),
            CONSTRAINT PK_E912_AbonoCuotaAnterior PRIMARY KEY(IdTransaccion,IdCuota)
        );
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoAbonoCuotaAnterior')
                   AND name=N'IX_E912_AbonoCuotaAnterior_Cuota')
        CREATE INDEX IX_E912_AbonoCuotaAnterior_Cuota
            ON Credito.CreditoAbonoCuotaAnterior(IdCuota,IdTransaccion);
    IF OBJECT_ID(N'Credito.CreditoCancelacionEfectivo',N'U') IS NULL
        CREATE TABLE Credito.CreditoCancelacionEfectivo (
            IdPago bigint NOT NULL PRIMARY KEY REFERENCES Transacciones.Transaccion(IdTransaccion),
            IdDeposito bigint NOT NULL UNIQUE REFERENCES Transacciones.Transaccion(IdTransaccion),
            IdCredito bigint NOT NULL REFERENCES Credito.Credito(IdCredito),
            CONSTRAINT CK_E912_Efectivo_Transacciones CHECK (IdPago<>IdDeposito)
        );
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
