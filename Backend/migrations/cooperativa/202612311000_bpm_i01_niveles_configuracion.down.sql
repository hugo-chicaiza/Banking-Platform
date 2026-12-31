-- multientidad: una-vez
/* Revierte las clases y los vinculos. Se niega si alguna entidad ya los usa. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57993, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
-- Con la politica activa ni dbo ve las filas sin contexto: se apaga para mirar las de
-- todas las entidades. Es transaccional; un rechazo la deja como estaba.
DECLARE @politicas nvarchar(max) = (
    SELECT STRING_AGG(CONVERT(nvarchar(max), N'ALTER SECURITY POLICY '
        + QUOTENAME(SCHEMA_NAME(schema_id)) + N'.' + QUOTENAME(name)
        + N' WITH (STATE = OFF);'), N'')
    FROM sys.security_policies WHERE is_enabled = 1 AND schema_id = SCHEMA_ID(N'Aislamiento'));
DECLARE @encender nvarchar(max) = REPLACE(@politicas, N'STATE = OFF', N'STATE = ON');
IF @politicas IS NOT NULL EXEC sys.sp_executesql @politicas;

IF EXISTS (SELECT 1 FROM Credito.Configuracion WHERE Clase IN ('escalamientos','aprobadores'))
    THROW 57995, N'La reversion eliminaria configuracion de aprobacion.', 1;
IF EXISTS (SELECT 1 FROM Clientes.ClienteRelacion WHERE TipoRelacion IN ('SujetoCupo','Vinculado'))
    THROW 57995, N'La reversion eliminaria vinculos registrados.', 1;

DECLARE @clase sysname = (
    SELECT cc.name FROM sys.check_constraints cc
    JOIN sys.columns c ON c.object_id=cc.parent_object_id AND c.column_id=cc.parent_column_id
    WHERE cc.parent_object_id=OBJECT_ID(N'Credito.Configuracion') AND c.name=N'Clase');
IF @clase IS NOT NULL
BEGIN
    DECLARE @quitar nvarchar(400) =
        N'ALTER TABLE Credito.Configuracion DROP CONSTRAINT ' + QUOTENAME(@clase) + N';';
    EXEC sys.sp_executesql @quitar;
END;
ALTER TABLE Credito.Configuracion WITH CHECK ADD CONSTRAINT CK_CreditoConfiguracion_Clase
    CHECK (Clase IN ('tasas','seguros','impuestos','condiciones','niveles','categorias','recargos','bandas'));
DELETE Catalogo.TipoRelacionCliente WHERE Codigo IN ('SujetoCupo','Vinculado');
IF @encender IS NOT NULL EXEC sys.sp_executesql @encender;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
