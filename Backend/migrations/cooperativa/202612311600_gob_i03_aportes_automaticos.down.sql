-- multientidad: una-vez
/* GOB-I03 · Retira las tablas solo si están vacías. Con ellas se va el tipo de
   transacción; la clase de documento se desactiva. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Cuentas.AporteAutomaticoCobro', N'U') IS NOT NULL
BEGIN
    -- Sin la política se ven las filas de todas las entidades
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        DROP FILTER PREDICATE ON Cuentas.AporteAutomaticoCobro,
        DROP BLOCK PREDICATE ON Cuentas.AporteAutomaticoCobro;');
    IF EXISTS (SELECT 1 FROM Cuentas.AporteAutomaticoCobro WITH (TABLOCKX, HOLDLOCK))
        THROW 57994, N'Cuentas.AporteAutomaticoCobro tiene registros y debe conservarse.', 1;
    DROP TABLE Cuentas.AporteAutomaticoCobro;
END;
IF OBJECT_ID(N'Cuentas.AporteAutomatico', N'U') IS NOT NULL
BEGIN
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        DROP FILTER PREDICATE ON Cuentas.AporteAutomatico,
        DROP BLOCK PREDICATE ON Cuentas.AporteAutomatico;');
    IF EXISTS (SELECT 1 FROM Cuentas.AporteAutomatico WITH (TABLOCKX, HOLDLOCK))
        THROW 57994, N'Cuentas.AporteAutomatico tiene registros y debe conservarse.', 1;
    DROP TABLE Cuentas.AporteAutomatico;
END;
-- Sin cobros no hay transacciones de este tipo: la tabla vacía ya lo comprobó
DELETE FROM Transacciones.TipoTransaccionCanal WHERE CodigoTipo = 'Aporte_Debito_Ahorro';
DELETE FROM Transacciones.TipoTransaccion WHERE CodigoTipo = 'Aporte_Debito_Ahorro';
-- Puede haber archivos cargados de otra entidad que aquí no se ven: se desactiva
UPDATE Catalogo.ClaseDocumentoCliente SET Estado = 'I' WHERE Codigo = 'AUTORIZACION_DEBITO';
COMMIT TRANSACTION;
