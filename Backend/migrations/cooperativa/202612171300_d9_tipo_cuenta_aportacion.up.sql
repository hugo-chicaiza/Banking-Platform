SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57810, N'Confirme la base destino del catálogo de aportaciones.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH(N'ProductosFinancieros.Producto', N'TipoCuenta') IS NULL
       OR ISNULL(COLUMNPROPERTY(OBJECT_ID(N'ProductosFinancieros.Producto'), N'TipoCuenta', 'AllowsNull'), -1) <> 1
       OR ISNULL(COLUMNPROPERTY(OBJECT_ID(N'Cuentas.Cuenta'), N'IdProducto', 'AllowsNull'), -1) <> 0
       OR ISNULL(COLUMNPROPERTY(OBJECT_ID(N'Cuentas.Cuenta'), N'IdSubProducto', 'AllowsNull'), -1) <> 0
       OR ISNULL(COLUMNPROPERTY(OBJECT_ID(N'ProductosFinancieros.SubProducto'), N'IdProducto', 'AllowsNull'), -1) <> 0
        THROW 57810, N'El esquema de Producto, SubProducto o Cuenta difiere del esperado.', 1;

    -- Las dos relaciones previas deben existir y estar validadas.
    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys f JOIN sys.foreign_key_columns k ON k.constraint_object_id=f.object_id
        WHERE f.parent_object_id=OBJECT_ID(N'ProductosFinancieros.Producto')
          AND f.referenced_object_id=OBJECT_ID(N'ProductosFinancieros.TipoProducto')
          AND COL_NAME(k.parent_object_id,k.parent_column_id)=N'IdTipoProducto'
          AND COL_NAME(k.referenced_object_id,k.referenced_column_id)=N'IdTipoProducto'
          AND f.is_disabled=0 AND f.is_not_trusted=0
    ) OR NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys f JOIN sys.foreign_key_columns k ON k.constraint_object_id=f.object_id
        WHERE f.parent_object_id=OBJECT_ID(N'ProductosFinancieros.SubProducto')
          AND f.referenced_object_id=OBJECT_ID(N'ProductosFinancieros.Producto')
          AND COL_NAME(k.parent_object_id,k.parent_column_id)=N'IdProducto'
          AND COL_NAME(k.referenced_object_id,k.referenced_column_id)=N'IdProducto'
          AND f.is_disabled=0 AND f.is_not_trusted=0
    )
        THROW 57810, N'Reconcilie las claves de Producto y SubProducto antes de aplicar D9.', 1;

    IF EXISTS (
        SELECT 1 FROM ProductosFinancieros.Producto p WITH (TABLOCKX,HOLDLOCK)
        LEFT JOIN ProductosFinancieros.TipoProducto t WITH (HOLDLOCK)
          ON t.IdTipoProducto=p.IdTipoProducto
        WHERE CASE
            WHEN p.TipoProducto IS NULL THEN 1
            WHEN t.Codigo='CERTIFICADO_APORTACION' THEN
                CASE WHEN p.TipoProducto='Cuenta' AND p.TipoCuenta IS NULL THEN 0 ELSE 1 END
            WHEN p.TipoProducto='Cuenta' THEN
                CASE WHEN t.IdTipoProducto IS NOT NULL AND p.TipoCuenta IN ('Ahorro','Corriente') THEN 0 ELSE 1 END
            WHEN p.TipoCuenta IS NULL THEN 0 ELSE 1 END = 1
    )
        THROW 57810, N'Hay productos con clasificación incompatible. Ejecute el diagnóstico D9.', 1;

    IF EXISTS (
        SELECT 1 FROM Cuentas.Cuenta c WITH (HOLDLOCK)
        LEFT JOIN ProductosFinancieros.SubProducto s WITH (HOLDLOCK)
          ON s.IdSubProducto=c.IdSubProducto AND s.IdProducto=c.IdProducto
        WHERE s.IdSubProducto IS NULL
    )
        THROW 57810, N'Hay cuentas cuyo modelo comercial no pertenece al producto indicado.', 1;

    IF OBJECT_ID(N'ProductosFinancieros.CK_Producto_TipoCuenta', N'C') IS NULL
        THROW 57810, N'Falta CK_Producto_TipoCuenta. Revise el historial de migraciones.', 1;
    ALTER TABLE ProductosFinancieros.Producto DROP CONSTRAINT CK_Producto_TipoCuenta;
    ALTER TABLE ProductosFinancieros.Producto WITH CHECK ADD CONSTRAINT CK_Producto_TipoCuenta
        CHECK (TipoProducto IS NOT NULL AND ((TipoProducto='Cuenta' AND IdTipoProducto IS NOT NULL
                AND (TipoCuenta IS NULL OR TipoCuenta IN ('Ahorro','Corriente')))
               OR (TipoProducto<>'Cuenta' AND TipoCuenta IS NULL)));

    IF NOT EXISTS (
        SELECT f.object_id FROM sys.foreign_keys f
        JOIN sys.foreign_key_columns k ON k.constraint_object_id=f.object_id
        WHERE f.parent_object_id=OBJECT_ID(N'Cuentas.Cuenta')
          AND f.referenced_object_id=OBJECT_ID(N'ProductosFinancieros.SubProducto')
          AND f.is_disabled=0 AND f.is_not_trusted=0
        GROUP BY f.object_id
        HAVING COUNT(*)=2 AND SUM(CASE
            WHEN COL_NAME(k.parent_object_id,k.parent_column_id)=N'IdSubProducto'
             AND COL_NAME(k.referenced_object_id,k.referenced_column_id)=N'IdSubProducto' THEN 1
            WHEN COL_NAME(k.parent_object_id,k.parent_column_id)=N'IdProducto'
             AND COL_NAME(k.referenced_object_id,k.referenced_column_id)=N'IdProducto' THEN 1
            ELSE 0 END)=2
    )
    BEGIN
        IF NOT EXISTS (
            SELECT i.index_id FROM sys.indexes i JOIN sys.index_columns k
              ON k.object_id=i.object_id AND k.index_id=i.index_id
            WHERE i.object_id=OBJECT_ID(N'ProductosFinancieros.SubProducto')
              AND i.is_unique=1 AND i.is_disabled=0 AND i.has_filter=0 AND k.key_ordinal>0
            GROUP BY i.index_id
            HAVING COUNT(*)=2 AND SUM(CASE
                WHEN k.key_ordinal=1 AND COL_NAME(k.object_id,k.column_id)=N'IdSubProducto' THEN 1
                WHEN k.key_ordinal=2 AND COL_NAME(k.object_id,k.column_id)=N'IdProducto' THEN 1
                ELSE 0 END)=2
        )
            ALTER TABLE ProductosFinancieros.SubProducto ADD CONSTRAINT UQ_D9_SubProducto_Producto
                UNIQUE (IdSubProducto, IdProducto);
        ALTER TABLE Cuentas.Cuenta WITH CHECK ADD CONSTRAINT FK_D9_Cuenta_SubProducto_Producto
            FOREIGN KEY (IdSubProducto, IdProducto)
            REFERENCES ProductosFinancieros.SubProducto (IdSubProducto, IdProducto);
    END;

    EXEC sys.sp_executesql N'
    CREATE OR ALTER TRIGGER ProductosFinancieros.trg_D9_Producto_Clasificacion
    ON ProductosFinancieros.Producto AFTER INSERT, UPDATE AS
    BEGIN
        SET NOCOUNT ON;
        IF NOT (UPDATE(IdTipoProducto) OR UPDATE(TipoProducto) OR UPDATE(TipoCuenta)) RETURN;
        IF EXISTS (
            SELECT 1 FROM inserted i
            LEFT JOIN ProductosFinancieros.TipoProducto t WITH (HOLDLOCK)
              ON t.IdTipoProducto=i.IdTipoProducto
            WHERE CASE
                WHEN t.Codigo=''CERTIFICADO_APORTACION'' THEN
                    CASE WHEN i.TipoProducto=''Cuenta'' AND i.TipoCuenta IS NULL THEN 0 ELSE 1 END
                WHEN i.TipoProducto=''Cuenta'' THEN
                    CASE WHEN t.IdTipoProducto IS NOT NULL AND i.TipoCuenta IN (''Ahorro'',''Corriente'') THEN 0 ELSE 1 END
                WHEN i.TipoCuenta IS NULL THEN 0 ELSE 1 END = 1
        )
            THROW 57810, N''El tipo técnico y la clasificación de cuenta son incompatibles.'', 1;

        IF EXISTS (
            SELECT 1 FROM inserted i JOIN deleted d ON d.IdProducto=i.IdProducto
            LEFT JOIN ProductosFinancieros.TipoProducto nuevo WITH (HOLDLOCK)
              ON nuevo.IdTipoProducto=i.IdTipoProducto
            LEFT JOIN ProductosFinancieros.TipoProducto anterior WITH (HOLDLOCK)
              ON anterior.IdTipoProducto=d.IdTipoProducto
            WHERE (CASE WHEN nuevo.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
               <> (CASE WHEN anterior.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
              AND EXISTS (SELECT 1 FROM Cuentas.Cuenta c WITH (HOLDLOCK) WHERE c.IdProducto=i.IdProducto)
        )
            THROW 57810, N''El producto tiene cuentas emitidas y no puede cambiar a o desde certificados.'', 1;
    END;';

    -- Evita cambiar la clasificación indirectamente por un renombre del catálogo.
    EXEC sys.sp_executesql N'
    CREATE OR ALTER TRIGGER ProductosFinancieros.trg_D9_TipoProducto_Clasificacion
    ON ProductosFinancieros.TipoProducto AFTER UPDATE AS
    BEGIN
        SET NOCOUNT ON;
        IF NOT UPDATE(Codigo) RETURN;
        IF EXISTS (
            SELECT 1 FROM inserted i JOIN deleted d ON d.IdTipoProducto=i.IdTipoProducto
            WHERE (CASE WHEN i.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
               <> (CASE WHEN d.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
              AND EXISTS (SELECT 1 FROM ProductosFinancieros.Producto p WITH (HOLDLOCK)
                          WHERE p.IdTipoProducto=i.IdTipoProducto)
        )
            THROW 57810, N''No se puede cambiar el código de certificados de un tipo utilizado.'', 1;
    END;';

    EXEC sys.sp_executesql N'
    CREATE OR ALTER TRIGGER Cuentas.trg_D9_Cuenta_Clasificacion
    ON Cuentas.Cuenta AFTER UPDATE AS
    BEGIN
        SET NOCOUNT ON;
        IF NOT UPDATE(IdProducto) RETURN;
        IF EXISTS (
            SELECT 1 FROM inserted i JOIN deleted d ON d.IdCuenta=i.IdCuenta
            JOIN ProductosFinancieros.Producto nuevo WITH (HOLDLOCK) ON nuevo.IdProducto=i.IdProducto
            JOIN ProductosFinancieros.Producto anterior WITH (HOLDLOCK) ON anterior.IdProducto=d.IdProducto
            LEFT JOIN ProductosFinancieros.TipoProducto tn WITH (HOLDLOCK) ON tn.IdTipoProducto=nuevo.IdTipoProducto
            LEFT JOIN ProductosFinancieros.TipoProducto ta WITH (HOLDLOCK) ON ta.IdTipoProducto=anterior.IdTipoProducto
            WHERE (CASE WHEN tn.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
               <> (CASE WHEN ta.Codigo=''CERTIFICADO_APORTACION'' THEN 1 ELSE 0 END)
        )
            THROW 57810, N''Una cuenta emitida no puede cambiar a o desde certificados.'', 1;
    END;';
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
