/* E2-04 (#373) · Contabilidad.TiposAsiento: RequiereAprobacion y Modulo.
   - RequiereAprobacion bit NOT NULL, con DF_TiposAsiento_RequiereAprobacion DEFAULT (0).
     Semilla = EsManual (igual que el SQL del issue: 1 donde EsManual = 1). Por ahora solo
     se guarda: los asientos manuales de E4-04 siguen pasando siempre por aprobación; el
     flujo sin aprobación va en otro issue.
   - Modulo varchar(30) NOT NULL, con CK_TiposAsiento_Modulo (Caja, ATM, Creditos, Cuentas
     o Contabilidad). Semilla por lista explícita de los 38 códigos de dev. Si queda un tipo
     sin módulo, falla (57373) y no cambia nada. Un código de la lista que no exista en la
     base no es error. Los tipos que se creen después deben traer su Modulo.
   Un solo lote y una transacción. Lo que usa las columnas nuevas va con sp_executesql,
   porque se compila al ejecutarse. Sin tablas variables: la lista va en VALUES y toma la
   intercalación de TiposAsiento.Codigo al comparar.
   Idempotente: si las columnas ya existen, comprueba su forma y termina sin cambios.
   Revertir: .down.sql (quita el CHECK, el DEFAULT y las dos columnas). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57373, 'Confirme la base destino (tipos de asiento E2-04).', 1;
IF OBJECT_ID(N'Contabilidad.TiposAsiento', N'U') IS NULL
    THROW 57373, 'Falta Contabilidad.TiposAsiento.', 1;

IF COL_LENGTH('Contabilidad.TiposAsiento', 'RequiereAprobacion') IS NOT NULL
    OR COL_LENGTH('Contabilidad.TiposAsiento', 'Modulo') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Contabilidad.TiposAsiento')
            AND name = 'RequiereAprobacion' AND system_type_id = TYPE_ID('bit')
            AND is_nullable = 0
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('Contabilidad.TiposAsiento')
            AND name = 'Modulo' AND system_type_id = TYPE_ID('varchar')
            AND max_length = 30 AND is_nullable = 0
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.default_constraints
        WHERE parent_object_id = OBJECT_ID('Contabilidad.TiposAsiento')
            AND name = 'DF_TiposAsiento_RequiereAprobacion'
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID('Contabilidad.TiposAsiento')
            AND name = 'CK_TiposAsiento_Modulo'
            AND is_disabled = 0 AND is_not_trusted = 0
    )
        THROW 57373, 'La instalacion previa de RequiereAprobacion y Modulo esta incompleta.', 1;

    RETURN;
END;

BEGIN TRANSACTION;

ALTER TABLE Contabilidad.TiposAsiento ADD
    RequiereAprobacion bit NOT NULL
        CONSTRAINT DF_TiposAsiento_RequiereAprobacion DEFAULT (0),
    Modulo varchar(30) NULL;

EXEC sys.sp_executesql N'
UPDATE Contabilidad.TiposAsiento SET RequiereAprobacion = EsManual;

UPDATE t SET t.Modulo = m.Modulo
FROM Contabilidad.TiposAsiento AS t
JOIN (VALUES
    -- Caja (11)
    (''BOVEDA_EXCEDENTE'', ''Caja''),
    (''BOVEDA_FALTANTE'', ''Caja''),
    (''BOVEDA_PROVISION'', ''Caja''),
    (''BOVEDA_SOBRANTE'', ''Caja''),
    (''BOVEDA_TRASLADO'', ''Caja''),
    (''CAJA_DEPOSITO'', ''Caja''),
    (''CAJA_DEVOLUCION'', ''Caja''),
    (''CAJA_DOTACION'', ''Caja''),
    (''CAJA_FALTANTE'', ''Caja''),
    (''CAJA_RETIRO'', ''Caja''),
    (''CAJA_SOBRANTE'', ''Caja''),
    -- ATM (6)
    (''ATM_DOTACION'', ''ATM''),
    (''ATM_FALTANTE'', ''ATM''),
    (''ATM_RETIRO'', ''ATM''),
    (''ATM_SOBRANTE'', ''ATM''),
    (''DEV_ATM'', ''ATM''),
    (''RED_COMISION'', ''ATM''),
    -- Creditos (4)
    (''CREDITO_DESEMBOLSO'', ''Creditos''),
    (''CREDITO_INTERES_DEVENGO'', ''Creditos''),
    (''CREDITO_PAGO'', ''Creditos''),
    (''CREDITO_SEGURO_COBRO_CUENTA'', ''Creditos''),
    -- Cuentas (7)
    (''CUENTAS_COMISION'', ''Cuentas''),
    (''CUENTAS_INTERES_CAPITALIZACION'', ''Cuentas''),
    (''CUENTAS_INTERES_DEVENGO'', ''Cuentas''),
    (''CUENTAS_LIBERACION'', ''Cuentas''),
    (''CUENTAS_RECLASIFICACION'', ''Cuentas''),
    (''CUENTAS_RETENCION'', ''Cuentas''),
    (''CUENTAS_TRANSFERENCIA'', ''Cuentas''),
    -- Contabilidad (10)
    (''APORTE_CERTIFICADO'', ''Contabilidad''),
    (''APORTE_REDENCION'', ''Contabilidad''),
    (''ASIENTO_MANUAL'', ''Contabilidad''),
    (''CON_DEPOSITOS_NO_CUBIERTOS'', ''Contabilidad''),
    (''CON_PRIMA_SEGURO_DEPOSITOS'', ''Contabilidad''),
    (''CONTA_PAGO_RETENCIONES'', ''Contabilidad''),
    (''CONTA_PAGO_SEGUROS'', ''Contabilidad''),
    (''MANUAL_APERTURA'', ''Contabilidad''),
    (''MANUAL_GENERAL'', ''Contabilidad''),
    (''MANUAL_RECLASIFICACION'', ''Contabilidad'')
) AS m (Codigo, Modulo) ON m.Codigo = t.Codigo;

IF EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Modulo IS NULL)
    THROW 57373, ''Hay tipos de asiento sin modulo: agreguelos a la lista de la migracion.'', 1;

ALTER TABLE Contabilidad.TiposAsiento ALTER COLUMN Modulo varchar(30) NOT NULL;
ALTER TABLE Contabilidad.TiposAsiento WITH CHECK ADD CONSTRAINT CK_TiposAsiento_Modulo
    CHECK (Modulo IN (''Caja'', ''ATM'', ''Creditos'', ''Cuentas'', ''Contabilidad''));

IF EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE RequiereAprobacion <> EsManual)
    THROW 57373, ''RequiereAprobacion no quedo igual a EsManual.'', 1;';

COMMIT TRANSACTION;
