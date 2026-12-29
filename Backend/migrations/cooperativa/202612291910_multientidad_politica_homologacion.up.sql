/* Una politica por esquema: los predicados de Catalogo.HomologacionCiiu pasan de su
   politica propia a Aislamiento.Entidad_Catalogo, en una sola transaccion (el cambio de
   politica bloquea la tabla hasta confirmar: no hay un momento sin predicados).
   Repetible. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57996, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
DECLARE @tabla int = OBJECT_ID(N'Catalogo.HomologacionCiiu', N'U');
DECLARE @propia int = OBJECT_ID(N'Aislamiento.Entidad_HomologacionCiiu');
DECLARE @esquema int = OBJECT_ID(N'Aislamiento.Entidad_Catalogo');
IF @tabla IS NOT NULL AND @esquema IS NULL
    THROW 57996, N'Falta la politica Aislamiento.Entidad_Catalogo.', 1;

IF @tabla IS NOT NULL AND @propia IS NOT NULL
BEGIN
    IF (SELECT COUNT(*) FROM sys.security_predicates WHERE object_id = @propia) <> 2
        OR (SELECT COUNT(DISTINCT predicate_type_desc) FROM sys.security_predicates
            WHERE object_id = @propia AND target_object_id = @tabla AND operation IS NULL) <> 2
        OR EXISTS (SELECT 1 FROM sys.security_predicates
                   WHERE object_id = @esquema AND target_object_id = @tabla)
        THROW 57997, N'Las politicas de homologaciones CIIU no estan como se esperaba.', 1;
    -- Pasar de una politica activa a una apagada dejaria la tabla sin aislar
    IF EXISTS (SELECT 1 FROM sys.security_policies WHERE object_id = @propia AND is_enabled = 1)
        AND NOT EXISTS (SELECT 1 FROM sys.security_policies
                        WHERE object_id = @esquema AND is_enabled = 1)
        THROW 57997, N'La politica de Catalogo esta apagada.', 1;

    EXEC(N'DROP SECURITY POLICY Aislamiento.Entidad_HomologacionCiiu;');
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Catalogo.HomologacionCiiu,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Catalogo.HomologacionCiiu;');
END;

IF @tabla IS NOT NULL
    AND ((SELECT COUNT(*) FROM sys.security_predicates WHERE target_object_id = @tabla) <> 2
         OR (SELECT COUNT(DISTINCT predicate_type_desc) FROM sys.security_predicates
             WHERE object_id = @esquema AND target_object_id = @tabla
               AND operation IS NULL) <> 2)
    THROW 57997, N'El aislamiento de homologaciones CIIU quedo incompleto.', 1;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
