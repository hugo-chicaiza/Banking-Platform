SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57290, 'Falta confirmar la base destino.', 1;

BEGIN TRANSACTION;
DROP INDEX UX_Cliente_EmailPrincipal ON Clientes.Cliente;
ALTER TABLE Clientes.Cliente DROP COLUMN EmailPrincipalNormalizado;
ALTER TABLE Clientes.Cliente ALTER COLUMN Email varchar(150) NULL;
ALTER TABLE Clientes.Cliente ADD EmailRevision uniqueidentifier NOT NULL
    CONSTRAINT DF_Cliente_EmailRevision DEFAULT NEWID();
ALTER TABLE Clientes.Cliente ADD EmailPrincipalNormalizado AS (
    LOWER(LTRIM(RTRIM(Email))) COLLATE Latin1_General_100_BIN2
) PERSISTED;
CREATE UNIQUE INDEX UX_Cliente_EmailPrincipal ON Clientes.Cliente(EmailPrincipalNormalizado)
    WHERE Email IS NOT NULL AND Email <> '';

CREATE TABLE Clientes.ContactoTutor (
    IdContacto bigint IDENTITY PRIMARY KEY,
    IdCliente int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
    IdRelacion int NOT NULL REFERENCES Clientes.ClienteRelacion(IdRelacion),
    EmailRevision uniqueidentifier NOT NULL,
    ConfirmadoPor int NOT NULL,
    ConfirmadoEn datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    FinalizadoEn datetime2 NULL,
    MotivoFin varchar(32) NULL
);
CREATE UNIQUE INDEX UX_ContactoTutor_Vigente ON Clientes.ContactoTutor(IdCliente)
    WHERE FinalizadoEn IS NULL;
CREATE INDEX IX_ContactoTutor_Relacion ON Clientes.ContactoTutor(IdRelacion)
    INCLUDE (IdCliente) WHERE FinalizadoEn IS NULL;

EXEC(N'CREATE TRIGGER Clientes.TR_Cliente_EmailRevision ON Clientes.Cliente AFTER UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(Email) RETURN;
    DECLARE @cambiados TABLE (IdCliente int PRIMARY KEY);
    INSERT @cambiados
    SELECT i.IdCliente FROM inserted i JOIN deleted d ON d.IdCliente=i.IdCliente
    WHERE ISNULL(i.Email, '''') COLLATE Latin1_General_100_BIN2 <>
          ISNULL(d.Email, '''') COLLATE Latin1_General_100_BIN2;
    UPDATE c SET EmailRevision=NEWID()
    FROM Clientes.Cliente c JOIN @cambiados x ON x.IdCliente=c.IdCliente;
    UPDATE ct SET FinalizadoEn=SYSUTCDATETIME(), MotivoFin=''CORREO_CAMBIO''
    FROM Clientes.ContactoTutor ct
    JOIN Clientes.ClienteRelacion r ON r.IdRelacion=ct.IdRelacion
    WHERE ct.FinalizadoEn IS NULL AND EXISTS (
        SELECT 1 FROM @cambiados x WHERE x.IdCliente IN (ct.IdCliente,r.IdClienteRelacionado)
    );
END;');
COMMIT TRANSACTION;
