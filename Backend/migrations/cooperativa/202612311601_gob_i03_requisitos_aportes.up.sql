-- multientidad: una-vez
/* GOB-I03 (#1028) · Aportación mínima y antigüedad como restricciones de un subproducto.
   No agrega ninguna a los productos: se programan y se aprueban como las demás. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;

BEGIN TRANSACTION;
INSERT ProductosFinancieros.TipoRestriccion (Codigo, Nombre, UsaDias, UsaMonto, UsaCantidad)
SELECT v.Codigo, v.Nombre, v.Dias, v.Monto, 0
FROM (VALUES ('APORTE_MINIMO', 'Aportes mínimos del cliente', 0, 1),
             ('ANTIGUEDAD_APORTES_DIAS', 'Días mínimos con aportes', 1, 0)) AS v(Codigo, Nombre, Dias, Monto)
WHERE NOT EXISTS (SELECT 1 FROM ProductosFinancieros.TipoRestriccion AS t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.Codigo = v.Codigo COLLATE DATABASE_DEFAULT);

ALTER TABLE ProductosFinancieros.ProductoRestriccion DROP CONSTRAINT IF EXISTS CK_ProductoRestriccion_Tipo;
EXEC(N'ALTER TABLE ProductosFinancieros.ProductoRestriccion WITH CHECK
    ADD CONSTRAINT CK_ProductoRestriccion_Tipo CHECK (
        (TipoRestriccion=''SIN_RETIROS'' AND Monto IS NULL AND Cantidad IS NULL AND (Dias IS NULL OR Dias>0))
        OR (TipoRestriccion=''SIN_RETIROS_DIAS'' AND Dias>0 AND Dias IS NOT NULL AND Monto IS NULL AND Cantidad IS NULL)
        OR (TipoRestriccion IN (''SALDO_MINIMO'',''SALDO_MAXIMO'',''APORTE_MINIMO'') AND Monto>0 AND Monto IS NOT NULL AND Dias IS NULL AND Cantidad IS NULL)
        OR (TipoRestriccion=''MAXIMO_CUENTAS_CLIENTE'' AND Cantidad>0 AND Cantidad IS NOT NULL AND Dias IS NULL AND Monto IS NULL)
        OR (TipoRestriccion=''SIN_TRANSFERENCIAS_SALIDA'' AND Dias IS NULL AND Monto IS NULL AND Cantidad IS NULL)
        OR (TipoRestriccion=''ANTIGUEDAD_APORTES_DIAS'' AND Dias>0 AND Dias IS NOT NULL AND Monto IS NULL AND Cantidad IS NULL)
    );');
COMMIT TRANSACTION;
