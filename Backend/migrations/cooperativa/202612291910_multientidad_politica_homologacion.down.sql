/* Devuelve los predicados de Catalogo.HomologacionCiiu a su politica propia, con el mismo
   estado (activa o apagada) que Aislamiento.Entidad_Catalogo, en una sola transaccion. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57996, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
DECLARE @tabla int = OBJECT_ID(N'Catalogo.HomologacionCiiu', N'U');
DECLARE @esquema int = OBJECT_ID(N'Aislamiento.Entidad_Catalogo');
IF @tabla IS NOT NULL AND OBJECT_ID(N'Aislamiento.Entidad_HomologacionCiiu') IS NULL
BEGIN
    IF @esquema IS NULL
        OR (SELECT COUNT(DISTINCT predicate_type_desc) FROM sys.security_predicates
            WHERE object_id = @esquema AND target_object_id = @tabla AND operation IS NULL) <> 2
        THROW 57997, N'Las politicas de homologaciones CIIU no estan como se esperaba.', 1;
    DECLARE @estado nvarchar(3) =
        (SELECT CASE WHEN is_enabled = 1 THEN N'ON' ELSE N'OFF' END
         FROM sys.security_policies WHERE object_id = @esquema);
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
        DROP FILTER PREDICATE ON Catalogo.HomologacionCiiu,
        DROP BLOCK PREDICATE ON Catalogo.HomologacionCiiu;');
    EXEC(N'CREATE SECURITY POLICY Aislamiento.Entidad_HomologacionCiiu
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.HomologacionCiiu,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.HomologacionCiiu
        WITH (STATE = ' + @estado + N', SCHEMABINDING = ON);');
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
