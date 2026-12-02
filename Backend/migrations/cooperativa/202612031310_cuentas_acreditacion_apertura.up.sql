SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de acreditacion de apertura.', 1;

BEGIN TRANSACTION;
ALTER TABLE Cuentas.CuentaAutorizado ADD
    IdVersionRepresentacion int NULL,
    ReferenciaAcreditacionApertura nvarchar(250) NULL;
GO
ALTER TABLE Cuentas.CuentaAutorizado ADD
    CONSTRAINT FK_CuentaAutorizado_Representacion FOREIGN KEY (IdVersionRepresentacion, IdClienteAutorizado)
        REFERENCES Clientes.RepresentanteEmpresarial(IdVersion, IdRepresentante),
    CONSTRAINT CK_CuentaAutorizado_Acreditacion CHECK (
        (IdVersionRepresentacion IS NULL AND ReferenciaAcreditacionApertura IS NULL)
        OR (IdVersionRepresentacion IS NOT NULL AND ReferenciaAcreditacionApertura IS NOT NULL
            AND LEN(ReferenciaAcreditacionApertura)>0 AND IdClienteRelacion IS NULL AND Rol='RepresentanteLegal')
    );
COMMIT TRANSACTION;
