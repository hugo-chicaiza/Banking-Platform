SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57790,'Confirme la base seguridad.',1;

UPDATE Sistema.Tarea SET Estado='I'
WHERE Codigo IN ('CLI_VENCER_DOCUMENTOS','CLI_RIESGO_POR_VENCER','CLI_MAYORIA_EDAD');
