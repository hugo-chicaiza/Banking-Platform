SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57508, 'Falta confirmar la base destino de representacion empresarial.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Clientes.RepresentacionEmpresarial WITH (TABLOCKX, HOLDLOCK))
    OR EXISTS (
        SELECT 1 FROM Clientes.Cliente WITH (TABLOCKX, HOLDLOCK)
        WHERE FechaConstitucion IS NOT NULL OR FechaNacimiento IS NULL
    )
    THROW 57508, 'La reversion eliminaria evidencia empresarial registrada.', 1;

DROP TABLE Clientes.ConsentimientoEmpresarial;
DROP TABLE Clientes.RepresentanteEmpresarial;
DROP TABLE Clientes.RepresentacionEmpresarial;
ALTER TABLE Clientes.Cliente DROP COLUMN FechaConstitucion;
ALTER TABLE Clientes.Cliente DROP CONSTRAINT CK_Cliente_Natural_FechaNacimiento;
ALTER TABLE Clientes.Cliente ALTER COLUMN FechaNacimiento date NOT NULL;
COMMIT TRANSACTION;
