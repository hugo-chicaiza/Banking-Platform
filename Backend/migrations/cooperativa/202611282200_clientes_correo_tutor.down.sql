SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57290, 'Falta confirmar la base destino.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Clientes.ContactoTutor)
    OR EXISTS (SELECT 1 FROM Clientes.Cliente WHERE Email IS NULL)
    THROW 57290, 'La reversión requiere conservar las autorizaciones y resolver los correos pendientes.', 1;

DROP TRIGGER Clientes.TR_Cliente_EmailRevision;
DROP TABLE Clientes.ContactoTutor;
DROP INDEX UX_Cliente_EmailPrincipal ON Clientes.Cliente;
ALTER TABLE Clientes.Cliente DROP CONSTRAINT DF_Cliente_EmailRevision;
ALTER TABLE Clientes.Cliente DROP COLUMN EmailRevision, EmailPrincipalNormalizado;
ALTER TABLE Clientes.Cliente ALTER COLUMN Email varchar(150) NOT NULL;
ALTER TABLE Clientes.Cliente ADD EmailPrincipalNormalizado AS (
    LOWER(LTRIM(RTRIM(Email))) COLLATE Latin1_General_100_BIN2
) PERSISTED;
CREATE UNIQUE INDEX UX_Cliente_EmailPrincipal ON Clientes.Cliente(EmailPrincipalNormalizado)
    WHERE Email IS NOT NULL AND Email <> '';
COMMIT TRANSACTION;
