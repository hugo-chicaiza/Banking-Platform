-- multientidad: por-entidad
/* #931 · No deshace los enlaces: son correctos, cumplen CK_Garante_Origen y la versión anterior
   los trata como a cualquier garante que es cliente. */
SET NOCOUNT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58440, N'Confirme la base destino de CLI-I02.', 1;
