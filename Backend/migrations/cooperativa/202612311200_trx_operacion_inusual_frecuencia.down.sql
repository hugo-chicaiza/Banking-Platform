-- multientidad: una-vez
/* #845 · Retira la frecuencia solo si ninguna operación, de ninguna entidad, depende de ella.
   Antes se revierte 202612311201 en cada entidad. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58470, N'Confirme la base destino.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.OperacionInusual', N'CantidadDia') IS NOT NULL
BEGIN
    -- Sin los predicados se ven las filas de todas las entidades; si algo falla, todo se revierte.
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        DROP FILTER PREDICATE ON Transacciones.OperacionInusual,
        DROP BLOCK PREDICATE ON Transacciones.OperacionInusual;');
    IF EXISTS (SELECT 1 FROM Transacciones.OperacionInusual WITH (TABLOCKX, HOLDLOCK)
               WHERE Acumulado <= Limite)
        THROW 58472, N'Hay operaciones retenidas solo por cantidad.', 1;
    ALTER TABLE Transacciones.OperacionInusual DROP CONSTRAINT IF EXISTS CK_OperacionInusual_Perfil;
    ALTER TABLE Transacciones.OperacionInusual WITH CHECK ADD CONSTRAINT CK_OperacionInusual_Perfil
        CHECK (PerfilCantidad >= 0 AND PerfilPromedio >= 0 AND Limite > 0 AND Acumulado > Limite);
    ALTER TABLE Transacciones.OperacionInusual DROP COLUMN CantidadDia, LimiteCantidad;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.OperacionInusual,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.OperacionInusual;');
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Transacciones')
          AND target_object_id = OBJECT_ID(N'Transacciones.OperacionInusual') AND operation IS NULL
          AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
        THROW 58473, N'Falta aislamiento de operaciones inusuales.', 1;
END;
-- Con valores de otra entidad, la clave foránea detiene la reversión.
DELETE FROM Parametros.Parametro WHERE Clave = 'TRX_INUSUAL_CANTIDAD_MINIMA';
COMMIT TRANSACTION;
