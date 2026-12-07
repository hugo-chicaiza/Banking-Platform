SET XACT_ABORT ON;
IF DB_NAME()<>N'CooperativaDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57710,'Confirme CooperativaDB para la idempotencia de mora E9-11.',1;
IF OBJECT_ID(N'Credito.CreditoCuotaMora',N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaMora',N'IdCuota') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaMora',N'FechaCalculo') IS NULL
    THROW 57710,'Falta la tabla o las columnas de periodo de CreditoCuotaMora.',1;

IF EXISTS (
    SELECT 1 FROM Credito.CreditoCuotaMora
    GROUP BY IdCuota,FechaCalculo HAVING COUNT_BIG(*)>1
)
    THROW 57711,'Hay periodos de mora duplicados. Concilie manualmente antes de crear el indice.',1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
      AND is_unique=0
)
    THROW 57712,'El indice de idempotencia existe pero no es unico.',1;

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
)
    CREATE UNIQUE INDEX UX_E911_CreditoCuotaMora_Cuota_Fecha
        ON Credito.CreditoCuotaMora(IdCuota,FechaCalculo);

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes i
    WHERE i.object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND i.name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha' AND i.is_unique=1
      AND (SELECT COUNT(*) FROM sys.index_columns ic
           WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.key_ordinal>0)=2
      AND EXISTS (SELECT 1 FROM sys.index_columns ic
                  WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id
                    AND ic.key_ordinal=1 AND COL_NAME(ic.object_id,ic.column_id)='IdCuota')
      AND EXISTS (SELECT 1 FROM sys.index_columns ic
                  WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id
                    AND ic.key_ordinal=2 AND COL_NAME(ic.object_id,ic.column_id)='FechaCalculo')
)
    THROW 57713,'El indice unico no tiene la clave (IdCuota, FechaCalculo) esperada.',1;
COMMIT TRANSACTION;

SELECT i.name AS Indice,i.is_unique,
       COL_NAME(ic.object_id,ic.column_id) AS Columna,ic.key_ordinal
FROM sys.indexes i
JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id
WHERE i.object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
  AND i.name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
ORDER BY ic.key_ordinal;
GO
