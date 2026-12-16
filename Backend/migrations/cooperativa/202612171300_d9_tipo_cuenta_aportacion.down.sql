SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57810, N'Confirme la base destino del catálogo de aportaciones.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF EXISTS (
        SELECT 1 FROM ProductosFinancieros.Producto p WITH (TABLOCKX,HOLDLOCK)
        JOIN ProductosFinancieros.TipoProducto t WITH (HOLDLOCK) ON t.IdTipoProducto=p.IdTipoProducto
        WHERE t.Codigo='CERTIFICADO_APORTACION'
    )
        THROW 57810, N'Existen productos de aportación. Conserve el esquema y los datos.', 1;

    DROP TRIGGER IF EXISTS ProductosFinancieros.trg_D9_Producto_Clasificacion;
    DROP TRIGGER IF EXISTS ProductosFinancieros.trg_D9_TipoProducto_Clasificacion;
    DROP TRIGGER IF EXISTS Cuentas.trg_D9_Cuenta_Clasificacion;
    ALTER TABLE Cuentas.Cuenta DROP CONSTRAINT IF EXISTS FK_D9_Cuenta_SubProducto_Producto;
    ALTER TABLE ProductosFinancieros.SubProducto DROP CONSTRAINT IF EXISTS UQ_D9_SubProducto_Producto;
    ALTER TABLE ProductosFinancieros.Producto DROP CONSTRAINT CK_Producto_TipoCuenta;
    ALTER TABLE ProductosFinancieros.Producto WITH CHECK ADD CONSTRAINT CK_Producto_TipoCuenta
        CHECK ((TipoProducto='Cuenta' AND TipoCuenta IN ('Ahorro','Corriente'))
               OR (TipoProducto<>'Cuenta' AND TipoCuenta IS NULL));
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
