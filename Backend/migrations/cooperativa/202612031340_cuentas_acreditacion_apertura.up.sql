SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de acreditacion de apertura.', 1;

-- La apertura puede haberse aplicado manualmente antes de registrar este archivo.
IF COL_LENGTH('Cuentas.CuentaAutorizado', 'IdVersionRepresentacion') IS NOT NULL
    OR COL_LENGTH('Cuentas.CuentaAutorizado', 'ReferenciaAcreditacionApertura') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Cuentas.CuentaAutorizado')
            AND name = 'IdVersionRepresentacion' AND system_type_id = TYPE_ID('int') AND is_nullable = 1
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Cuentas.CuentaAutorizado')
            AND name = 'ReferenciaAcreditacionApertura' AND system_type_id = TYPE_ID('nvarchar')
            AND max_length = 500 AND is_nullable = 1
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys
        WHERE parent_object_id = OBJECT_ID('Cuentas.CuentaAutorizado')
            AND referenced_object_id = OBJECT_ID('Clientes.RepresentanteEmpresarial')
            AND name = 'FK_CuentaAutorizado_Representacion'
            AND is_disabled = 0 AND is_not_trusted = 0
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID('Cuentas.CuentaAutorizado')
            AND name = 'CK_CuentaAutorizado_Acreditacion'
            AND is_disabled = 0 AND is_not_trusted = 0
    )
        THROW 57508, 'La instalacion previa de acreditacion de apertura esta incompleta.', 1;

    RETURN;
END;

BEGIN TRANSACTION;
ALTER TABLE Cuentas.CuentaAutorizado ADD
    IdVersionRepresentacion int NULL,
    ReferenciaAcreditacionApertura nvarchar(250) NULL;
EXEC(N'ALTER TABLE Cuentas.CuentaAutorizado ADD
    CONSTRAINT FK_CuentaAutorizado_Representacion FOREIGN KEY (IdVersionRepresentacion, IdClienteAutorizado)
        REFERENCES Clientes.RepresentanteEmpresarial(IdVersion, IdRepresentante),
    CONSTRAINT CK_CuentaAutorizado_Acreditacion CHECK (
        (IdVersionRepresentacion IS NULL AND ReferenciaAcreditacionApertura IS NULL)
        OR (IdVersionRepresentacion IS NOT NULL AND ReferenciaAcreditacionApertura IS NOT NULL
            AND LEN(ReferenciaAcreditacionApertura)>0 AND IdClienteRelacion IS NULL AND Rol=''RepresentanteLegal'')
    );');
COMMIT TRANSACTION;
