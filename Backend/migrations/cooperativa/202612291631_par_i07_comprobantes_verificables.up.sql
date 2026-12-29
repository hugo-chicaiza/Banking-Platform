-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57986, N'Confirme CooperativaDB como destino de PAR-I07.', 1;

DECLARE @impresion int = OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U');
IF @impresion IS NULL
   OR COL_LENGTH(N'Transacciones.ComprobanteImpresion', N'IdEntidad') IS NULL
   OR COL_LENGTH(N'Transacciones.Transaccion', N'IdEntidad') IS NULL
   OR OBJECT_ID(N'Parametros.DisenoComprobante', N'U') IS NULL
    THROW 57986, N'Faltan las migraciones de multientidad de transacciones o de personalización.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.security_predicates p
    JOIN sys.security_policies s ON s.object_id = p.object_id
    WHERE p.target_object_id = @impresion AND s.is_enabled = 1 AND p.predicate_type = 0
) OR NOT EXISTS (
    SELECT 1 FROM sys.security_predicates p
    JOIN sys.security_policies s ON s.object_id = p.object_id
    WHERE p.target_object_id = @impresion AND s.is_enabled = 1 AND p.predicate_type = 1
)
    THROW 57986, N'La bitácora de impresiones requiere su aislamiento activo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'Transacciones.ComprobanteImpresion', N'CodigoVerificacion') IS NULL
        ALTER TABLE Transacciones.ComprobanteImpresion ADD
            CodigoVerificacion char(32) COLLATE Latin1_General_100_BIN2 NULL;
    IF COL_LENGTH(N'Transacciones.ComprobanteImpresion', N'HashVerificacion') IS NULL
        ALTER TABLE Transacciones.ComprobanteImpresion ADD HashVerificacion binary(32) NULL;
    IF OBJECT_ID(N'Transacciones.CK_ComprobanteImpresion_Verificacion', N'C') IS NULL
        EXEC(N'ALTER TABLE Transacciones.ComprobanteImpresion WITH CHECK
            ADD CONSTRAINT CK_ComprobanteImpresion_Verificacion CHECK (
                (CodigoVerificacion IS NULL AND HashVerificacion IS NULL)
                OR (CodigoVerificacion IS NOT NULL AND HashVerificacion IS NOT NULL
                    AND CodigoVerificacion NOT LIKE ''%[^0-9A-F]%''));');
    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes WHERE object_id = @impresion
          AND name = N'UX_ComprobanteImpresion_CodigoVerificacion'
    )
        EXEC(N'CREATE UNIQUE INDEX UX_ComprobanteImpresion_CodigoVerificacion
            ON Transacciones.ComprobanteImpresion (IdEntidad, CodigoVerificacion)
            WHERE CodigoVerificacion IS NOT NULL;');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
