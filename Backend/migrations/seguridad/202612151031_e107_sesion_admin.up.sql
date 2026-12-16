IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57917, 'Confirme la base de Seguridad para aplicar E1-07.', 1;
IF OBJECT_ID(N'Seguridad.SesionInvalidada', N'U') IS NULL
    THROW 57917, 'Aplique primero 202612151030.', 1;

SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.CK_SesionInvalidada_Motivo', N'C') IS NULL
BEGIN
    DECLARE @anterior sysname;
    SELECT @anterior = name
    FROM sys.check_constraints
    WHERE parent_object_id = OBJECT_ID(N'Seguridad.SesionInvalidada')
      AND parent_column_id = COLUMNPROPERTY(parent_object_id, N'Motivo', 'ColumnId');
    IF @anterior IS NULL
        THROW 57917, 'Falta el control previo del motivo de invalidacion.', 1;
    DECLARE @ddl nvarchar(256) = N'ALTER TABLE Seguridad.SesionInvalidada DROP CONSTRAINT ' + QUOTENAME(@anterior);
    EXEC sys.sp_executesql @ddl;
    ALTER TABLE Seguridad.SesionInvalidada ALTER COLUMN Motivo varchar(20) NOT NULL;
    ALTER TABLE Seguridad.SesionInvalidada WITH CHECK ADD CONSTRAINT CK_SesionInvalidada_Motivo
        CHECK (Motivo IN ('Reemplazada', 'Logout', 'Administrador'));
END;
COMMIT TRANSACTION;
