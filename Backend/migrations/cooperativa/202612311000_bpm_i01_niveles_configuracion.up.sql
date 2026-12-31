-- multientidad: una-vez
/* BPM-I01.1/I01.2: clases `escalamientos` y `aprobadores` en la configuracion versionada de
   credito y vinculos que llevan la operacion al Consejo. Repetible; no crea tablas ni
   toca filas de ninguna entidad. Catalogo.TipoRelacionCliente es comun (AIS-I02).
   Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57993, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.Configuracion', N'U') IS NULL
   OR OBJECT_ID(N'Catalogo.TipoRelacionCliente', N'U') IS NULL
    THROW 57994, N'Faltan Credito.Configuracion o Catalogo.TipoRelacionCliente.', 1;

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
    CHECK (Clase IN ('tasas','seguros','impuestos','condiciones','niveles','categorias','recargos','bandas','escalamientos','aprobadores'));

INSERT Catalogo.TipoRelacionCliente (Codigo, Nombre, UnaVigente, RequiereSoporte, Estado)
SELECT s.Codigo, s.Nombre, 0, 0, 'A'
FROM (VALUES ('SujetoCupo', N'Sujeto a cupo de crédito'),
             ('Vinculado', N'Persona vinculada')) AS s(Codigo, Nombre)
WHERE NOT EXISTS (SELECT 1 FROM Catalogo.TipoRelacionCliente t WHERE t.Codigo = s.Codigo);
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
