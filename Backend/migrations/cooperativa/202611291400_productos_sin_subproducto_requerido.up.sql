/* El subproducto requerido ya no se usa (2026-11-29): la tarjeta exige una cuenta activa
   con su propia regla (TARJETA_REQUIERE_CUENTA_ACTIVA). Se retira la columna y su FK. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57522, 'Falta confirmar la base destino (subproducto requerido).', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = 'FK_E301_SubProducto_Requerido')
    ALTER TABLE ProductosFinancieros.SubProducto DROP CONSTRAINT FK_E301_SubProducto_Requerido;
IF COL_LENGTH('ProductosFinancieros.SubProducto', 'IdSubProductoRequerido') IS NOT NULL
    ALTER TABLE ProductosFinancieros.SubProducto DROP COLUMN IdSubProductoRequerido;
COMMIT TRANSACTION;
