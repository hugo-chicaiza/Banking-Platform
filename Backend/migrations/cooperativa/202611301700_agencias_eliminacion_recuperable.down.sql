SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de E0-10.', 1;

DECLARE @definicion nvarchar(max);
SELECT @definicion = definition
FROM sys.check_constraints
WHERE parent_object_id = OBJECT_ID(N'Organizacion.Agencia', N'U')
    AND name = N'CK_Agencia_Estado';

IF @definicion IS NULL
    THROW 57351, 'Falta la restriccion CK_Agencia_Estado.', 1;

IF @definicion LIKE N'%''E''%'
BEGIN
    BEGIN TRANSACTION;
    IF EXISTS (
        SELECT 1 FROM Organizacion.Agencia WITH (TABLOCKX, HOLDLOCK) WHERE Estado = 'E'
    )
        THROW 57351, 'Hay agencias eliminadas. Restaure esas agencias antes de revertir.', 1;

    ALTER TABLE Organizacion.Agencia DROP CONSTRAINT CK_Agencia_Estado;
    ALTER TABLE Organizacion.Agencia WITH CHECK
        ADD CONSTRAINT CK_Agencia_Estado CHECK (Estado IN ('A', 'I', 'C'));
    COMMIT TRANSACTION;
END;
