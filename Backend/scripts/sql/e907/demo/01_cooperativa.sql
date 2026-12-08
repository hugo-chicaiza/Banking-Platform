-- SSMS: conectar exclusivamente al laboratorio SQL local. E9-07, instrumentos QA.
SET XACT_ABORT ON;
IF DB_NAME() <> N'CooperativaDB_E7_Actual_Lab'
    THROW 57907,'Seleccionar CooperativaDB_E7_Actual_Lab.',1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento',N'U') IS NULL OR COL_LENGTH(N'Credito.CreditoPlanDocumento',N'PlanEstructurado') IS NULL
    THROW 57907,'Falta la version estructurada del plan E9.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoInstrumentoDemo',N'U') IS NULL
    CREATE TABLE Credito.CreditoInstrumentoDemo (
        IdSolicitud bigint NOT NULL,
        VersionPlan smallint NOT NULL,
        Tipo varchar(12) NOT NULL CONSTRAINT CK_E907_DemoTipo CHECK(Tipo IN ('PAGARE','CONTRATO')),
        VersionPlantilla varchar(40) NOT NULL,
        ClaveDocumento varchar(32) NOT NULL UNIQUE CHECK(DATALENGTH(ClaveDocumento)=32),
        HashSha256 binary(32) NOT NULL,
        CONSTRAINT PK_E907_Demo PRIMARY KEY(IdSolicitud,VersionPlan,Tipo),
        CONSTRAINT FK_E907_DemoPlan FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan)
    );
IF OBJECT_ID(N'Credito.FK_E907_DemoPlan',N'F') IS NULL OR COL_LENGTH(N'Credito.CreditoInstrumentoDemo',N'HashSha256')<>32
    THROW 57907,'Esquema de instrumento incompatible.',1;
COMMIT;
SELECT DB_NAME() AS Laboratorio, OBJECT_ID(N'Credito.FK_E907_DemoPlan',N'F') AS VinculoPlan;
