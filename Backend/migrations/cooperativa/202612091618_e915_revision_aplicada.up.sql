/* E9-15 #71. Atribución contable y versión aplicada de la revisión. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme la base destino para E9-15.',1;
IF OBJECT_ID(N'Credito.CreditoRevisionSolicitud',N'U') IS NULL
    THROW 57999,'Aplique primero el registro de solicitudes E9-15.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoRevisionAplicada (
        IdRevision bigint NOT NULL CONSTRAINT PK_E915_Aplicada PRIMARY KEY
            REFERENCES Credito.CreditoRevisionSolicitud(IdRevision),
        IdSolicitud bigint NOT NULL,
        VersionPlan smallint NOT NULL,
        FechaContable date NOT NULL REFERENCES Contabilidad.FechaContable(Fecha),
        IdAsiento int NOT NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
        CondicionAnterior varchar(15) NOT NULL,
        CondicionNueva varchar(15) NOT NULL,
        AplicadoPor int NOT NULL,
        FechaUTC datetime2(3) NOT NULL CONSTRAINT DF_E915_Aplicada_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_E915_Aplicada_Plan FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT UQ_E915_Aplicada_Plan UNIQUE(IdSolicitud,VersionPlan),
        CONSTRAINT UQ_E915_Aplicada_Asiento UNIQUE(IdAsiento),
        CONSTRAINT CK_E915_Aplicada_Condicion CHECK(
            CondicionAnterior IN ('ORIGINAL','REFINANCIADA','REESTRUCTURADA')
            AND CondicionNueva IN ('REFINANCIADA','REESTRUCTURADA'))
    );
END;
COMMIT TRANSACTION;
