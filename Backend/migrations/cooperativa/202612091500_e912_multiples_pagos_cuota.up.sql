/* E9-12 #37. Una cuota admite varios pagos, incluidos los posteriores a un reverso. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57982, 'Confirme CooperativaDB para la migracion E9-12.', 1;

DECLARE @tabla int = OBJECT_ID(N'Credito.CreditoCuotaPago', N'U');
IF @tabla IS NULL
    THROW 57982, 'Falta Credito.CreditoCuotaPago.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- Conservar una aplicacion por transaccion y cuota, incluso en esquemas heredados.
    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes i
        WHERE i.object_id=@tabla AND i.name=N'UX_E909_CuotaPago_Transaccion_Cuota'
          AND i.is_unique=1 AND i.is_disabled=0 AND i.has_filter=0
          AND 2=(SELECT COUNT(*) FROM sys.index_columns k
                 WHERE k.object_id=@tabla AND k.index_id=i.index_id AND k.key_ordinal>0)
          AND EXISTS (
              SELECT 1 FROM sys.index_columns k JOIN sys.columns c
                ON c.object_id=k.object_id AND c.column_id=k.column_id
              WHERE k.object_id=@tabla AND k.index_id=i.index_id
                AND k.key_ordinal=1 AND c.name=N'IdTransaccion'
          )
          AND EXISTS (
              SELECT 1 FROM sys.index_columns k JOIN sys.columns c
                ON c.object_id=k.object_id AND c.column_id=k.column_id
              WHERE k.object_id=@tabla AND k.index_id=i.index_id
                AND k.key_ordinal=2 AND c.name=N'IdCuota'
          )
    )
        THROW 57982, 'Falta la unicidad E9-09 por transaccion y cuota.', 1;

    IF OBJECT_ID(N'Credito.UQ_CreditoCuotaPago_Cuota', N'UQ') IS NOT NULL
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM sys.key_constraints u
            JOIN sys.index_columns k
              ON k.object_id=u.parent_object_id AND k.index_id=u.unique_index_id
            JOIN sys.columns c ON c.object_id=k.object_id AND c.column_id=k.column_id
            WHERE u.parent_object_id=@tabla AND u.name=N'UQ_CreditoCuotaPago_Cuota'
              AND k.key_ordinal=1 AND c.name=N'IdCuota'
              AND NOT EXISTS (
                  SELECT 1 FROM sys.index_columns otro WHERE otro.object_id=k.object_id
                    AND otro.index_id=k.index_id AND otro.key_ordinal>1
              )
        )
            THROW 57982, 'La restriccion heredada tiene una definicion inesperada.', 1;
        ALTER TABLE Credito.CreditoCuotaPago DROP CONSTRAINT UQ_CreditoCuotaPago_Cuota;
    END;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=@tabla
                   AND name=N'IX_E912_CuotaPago_Cuota')
        CREATE INDEX IX_E912_CuotaPago_Cuota ON Credito.CreditoCuotaPago(IdCuota);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
