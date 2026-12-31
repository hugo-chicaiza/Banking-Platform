-- multientidad: una-vez
/* GOB-I03 · Retira los dos tipos. El CHECK anterior valida todas las filas: si alguna entidad
   usa uno de los tipos, la reversa falla completa y no borra nada. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;

BEGIN TRANSACTION;
ALTER TABLE ProductosFinancieros.ProductoRestriccion DROP CONSTRAINT IF EXISTS CK_ProductoRestriccion_Tipo;
EXEC(N'ALTER TABLE ProductosFinancieros.ProductoRestriccion WITH CHECK
    ADD CONSTRAINT CK_ProductoRestriccion_Tipo CHECK (
        (TipoRestriccion=''SIN_RETIROS'' AND Monto IS NULL AND Cantidad IS NULL AND (Dias IS NULL OR Dias>0))
        OR (TipoRestriccion=''SIN_RETIROS_DIAS'' AND Dias>0 AND Dias IS NOT NULL AND Monto IS NULL AND Cantidad IS NULL)
        OR (TipoRestriccion IN (''SALDO_MINIMO'',''SALDO_MAXIMO'') AND Monto>0 AND Monto IS NOT NULL AND Dias IS NULL AND Cantidad IS NULL)
        OR (TipoRestriccion=''MAXIMO_CUENTAS_CLIENTE'' AND Cantidad>0 AND Cantidad IS NOT NULL AND Dias IS NULL AND Monto IS NULL)
        OR (TipoRestriccion=''SIN_TRANSFERENCIAS_SALIDA'' AND Dias IS NULL AND Monto IS NULL AND Cantidad IS NULL)
    );');
DELETE FROM ProductosFinancieros.TipoRestriccion
WHERE Codigo IN ('APORTE_MINIMO', 'ANTIGUEDAD_APORTES_DIAS');
COMMIT TRANSACTION;
