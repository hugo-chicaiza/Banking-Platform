SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, 'Confirme la base destino de E0-10.', 1;

DECLARE @longitud smallint, @intercalacion sysname;
SELECT @longitud = max_length, @intercalacion = collation_name
FROM sys.columns
WHERE object_id = OBJECT_ID(N'Organizacion.Agencia', N'U')
    AND name = N'Codigo' AND user_type_id = TYPE_ID(N'varchar') AND is_nullable = 0;

IF @longitud IS NULL OR @longitud NOT IN (10, 20)
    THROW 57351, 'Agencia.Codigo debe ser varchar(10) o varchar(20) NOT NULL.', 1;
IF @intercalacion COLLATE Latin1_General_100_BIN2 LIKE N'%[^A-Za-z0-9_]%'
    THROW 57351, 'La intercalacion de Agencia.Codigo no tiene un nombre valido.', 1;

IF @longitud = 10
BEGIN
    -- COLLATE exige un nombre literal. Se conserva el del catálogo, ya validado.
    DECLARE @ddl nvarchar(300) = N'ALTER TABLE Organizacion.Agencia ALTER COLUMN Codigo varchar(20) COLLATE '
        + @intercalacion + N' NOT NULL;';
    EXEC sys.sp_executesql @ddl;
END;
