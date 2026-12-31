-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58116, N'Confirme CooperativaDB como destino.', 1;
IF COL_LENGTH(N'Clientes.ClienteRelacion', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Catalogo.TipoRelacionCliente', N'VigenciaDesde') IS NULL
    THROW 58116, N'Faltan el aislamiento de relaciones o la vigencia del catálogo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Clientes.ClienteRelacion', N'GradoParentesco') IS NULL
        ALTER TABLE Clientes.ClienteRelacion ADD GradoParentesco tinyint NULL;
    IF OBJECT_ID(N'Clientes.CK_ClienteRelacion_GradoParentesco', N'C') IS NULL
        EXEC(N'ALTER TABLE Clientes.ClienteRelacion WITH CHECK ADD
            CONSTRAINT CK_ClienteRelacion_GradoParentesco CHECK (
                (TipoRelacion=''Consanguinidad'' AND GradoParentesco IS NOT NULL
                    AND GradoParentesco BETWEEN 1 AND 4)
                OR (TipoRelacion=''Afinidad'' AND GradoParentesco IS NOT NULL
                    AND GradoParentesco BETWEEN 1 AND 2)
                OR (TipoRelacion NOT IN (''Consanguinidad'',''Afinidad'') AND GradoParentesco IS NULL)
            );');

    INSERT Catalogo.TipoRelacionCliente (Codigo,Nombre,UnaVigente,RequiereSoporte)
    SELECT nuevos.Codigo, nuevos.Nombre, 0, 0
    FROM (VALUES ('Consanguinidad',N'Consanguinidad'),('Afinidad',N'Afinidad')) nuevos(Codigo,Nombre)
    WHERE NOT EXISTS (
        SELECT 1 FROM Catalogo.TipoRelacionCliente WITH (UPDLOCK,HOLDLOCK)
        WHERE Codigo=nuevos.Codigo
    );
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
