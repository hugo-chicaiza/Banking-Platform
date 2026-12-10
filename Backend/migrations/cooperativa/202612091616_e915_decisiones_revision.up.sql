/* E9-15 #71. Votos segregados y estado pendiente de aplicación. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57999,'Confirme la base destino para E9-15.',1;
IF OBJECT_ID(N'Credito.CreditoRevisionSolicitud',N'U') IS NULL
    THROW 57999,'Aplique primero la migración de solicitudes E9-15.',1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoRevisionSolicitud',N'Estado')=12
BEGIN
    DROP INDEX UX_E915_Revision_Pendiente ON Credito.CreditoRevisionSolicitud;
    ALTER TABLE Credito.CreditoRevisionSolicitud DROP CONSTRAINT CK_E915_Revision_Estado;
    ALTER TABLE Credito.CreditoRevisionSolicitud ALTER COLUMN Estado varchar(24) NOT NULL;
    ALTER TABLE Credito.CreditoRevisionSolicitud WITH CHECK ADD CONSTRAINT CK_E915_Revision_Estado
        CHECK(Estado IN ('PENDIENTE','RECHAZADA','PENDIENTE_APLICACION','APLICADA'));
    CREATE UNIQUE INDEX UX_E915_Revision_Pendiente ON Credito.CreditoRevisionSolicitud(IdCredito)
        WHERE Estado IN ('PENDIENTE','PENDIENTE_APLICACION');
END;

IF OBJECT_ID(N'Credito.CreditoRevisionVoto',N'U') IS NULL
BEGIN
    CREATE TABLE Credito.CreditoRevisionVoto (
        IdRevision bigint NOT NULL REFERENCES Credito.CreditoRevisionSolicitud(IdRevision),
        UsuarioID int NOT NULL,
        NivelJerarquia int NOT NULL,
        Decision varchar(10) NOT NULL,
        Observacion nvarchar(300) NOT NULL,
        FechaUTC datetime2(3) NOT NULL CONSTRAINT DF_E915_RevisionVoto_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_E915_RevisionVoto PRIMARY KEY(IdRevision,UsuarioID),
        CONSTRAINT CK_E915_RevisionVoto_Decision CHECK(Decision IN ('APROBAR','RECHAZAR')),
        CONSTRAINT CK_E915_RevisionVoto_Nivel CHECK(NivelJerarquia>0)
    );
END;
COMMIT TRANSACTION;
