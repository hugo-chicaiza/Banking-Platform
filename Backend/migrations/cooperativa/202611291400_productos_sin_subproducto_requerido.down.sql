/* Restaura la columna vacía (los valores retirados no se recuperan). Solo fuera de producción. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57522, 'Falta confirmar la base destino (subproducto requerido).', 1;

BEGIN TRANSACTION;
IF COL_LENGTH('ProductosFinancieros.SubProducto', 'IdSubProductoRequerido') IS NULL
    ALTER TABLE ProductosFinancieros.SubProducto ADD IdSubProductoRequerido int NULL
        CONSTRAINT FK_E301_SubProducto_Requerido REFERENCES ProductosFinancieros.SubProducto (IdSubProducto);
COMMIT TRANSACTION;
