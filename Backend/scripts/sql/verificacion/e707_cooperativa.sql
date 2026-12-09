/* CooperativaDB · solo lectura. Antes y después de 202611301900_comprobante_impresion. */
SELECT DB_NAME() AS Base,
       CASE
           WHEN OBJECT_ID(N'Transacciones.ComprobanteImpresion',N'U') IS NULL THEN 'SIN APLICAR'
           WHEN (SELECT COUNT(*) FROM sys.columns
                 WHERE object_id=OBJECT_ID(N'Transacciones.ComprobanteImpresion')
                   AND name IN ('IdImpresion','IdTransaccion','Tipo','ImpresoPor','Fecha'))=5
            AND EXISTS (SELECT 1 FROM sys.foreign_keys
                 WHERE parent_object_id=OBJECT_ID(N'Transacciones.ComprobanteImpresion')
                   AND referenced_object_id=OBJECT_ID(N'Transacciones.Transaccion') AND is_disabled=0)
            AND EXISTS (SELECT 1 FROM sys.check_constraints
                 WHERE parent_object_id=OBJECT_ID(N'Transacciones.ComprobanteImpresion')
                   AND name='CK_ComprobanteImpresion_Tipo' AND is_disabled=0)
            AND EXISTS (SELECT 1 FROM sys.indexes
                 WHERE object_id=OBJECT_ID(N'Transacciones.ComprobanteImpresion')
                   AND name='UX_ComprobanteImpresion_Original' AND is_unique=1 AND has_filter=1)
           THEN 'OK' ELSE 'REVISAR' END AS Migracion;
