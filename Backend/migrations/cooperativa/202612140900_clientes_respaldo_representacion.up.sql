SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57538, 'Confirme la base destino para el respaldo de representacion.', 1;
IF OBJECT_ID(N'Clientes.RepresentanteEmpresarial', N'U') IS NULL
   OR OBJECT_ID(N'Clientes.ClienteArchivo', N'U') IS NULL
    THROW 57538, 'Aplique las migraciones de representacion empresarial y archivos.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH('Clientes.RepresentanteEmpresarial','IdArchivoSoporte') IS NULL
    ALTER TABLE Clientes.RepresentanteEmpresarial ADD IdArchivoSoporte bigint NULL;
IF COL_LENGTH('Clientes.RepresentanteEmpresarial','IdArchivoContinuidad') IS NULL
    ALTER TABLE Clientes.RepresentanteEmpresarial ADD IdArchivoContinuidad bigint NULL;
IF OBJECT_ID(N'Clientes.FK_RepresentanteEmpresarial_ArchivoSoporte', N'F') IS NULL
    EXEC(N'ALTER TABLE Clientes.RepresentanteEmpresarial WITH CHECK
           ADD CONSTRAINT FK_RepresentanteEmpresarial_ArchivoSoporte FOREIGN KEY (IdArchivoSoporte)
           REFERENCES Clientes.ClienteArchivo(IdArchivo);');
IF OBJECT_ID(N'Clientes.FK_RepresentanteEmpresarial_ArchivoContinuidad', N'F') IS NULL
    EXEC(N'ALTER TABLE Clientes.RepresentanteEmpresarial WITH CHECK
           ADD CONSTRAINT FK_RepresentanteEmpresarial_ArchivoContinuidad FOREIGN KEY (IdArchivoContinuidad)
           REFERENCES Clientes.ClienteArchivo(IdArchivo);');
IF OBJECT_ID(N'Clientes.CK_RepresentanteEmpresarial_ArchivoContinuidad', N'C') IS NULL
    EXEC(N'ALTER TABLE Clientes.RepresentanteEmpresarial WITH CHECK
           ADD CONSTRAINT CK_RepresentanteEmpresarial_ArchivoContinuidad
           CHECK (IdArchivoContinuidad IS NULL OR RespaldoContinuidad IS NOT NULL);');
COMMIT TRANSACTION;
GO
