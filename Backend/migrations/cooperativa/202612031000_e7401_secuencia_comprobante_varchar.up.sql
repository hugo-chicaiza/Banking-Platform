/* E7-01 · Reconciliación de Transacciones.SecuenciaComprobante (202612011000).
   202612011000 está aplicada en Azure con IdAgencia char(3). Esta migración no la modifica: deja
   a todas las bases (Azure, laboratorios y bases nuevas) con el mismo esquema.
   - Si IdAgencia no es varchar(3), la convierte conservando los valores, la intercalación
     actual de la columna y la clave primaria PK_SecuenciaComprobante (mismo nombre y columnas).
   - Agrega CK_SecuenciaComprobante_Agencia: exactamente tres caracteres, la garantía que daba
     char(3) y que la aplicación ya exige (numeracion.reservar_comprobante_ventanilla).
   - La columna no tiene claves foráneas; se compara con Organizacion.Agencia.IdAgencia (char(3))
     con la misma intercalación, y char/varchar se comparan sin relleno en SQL Server.
   Idempotente y atómica: si falta cualquier pieza o cambia el número de filas, no se confirma. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57451, 'Confirme la base destino de la secuencia de comprobantes de E7-01.', 1;
IF OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U') IS NULL
    THROW 57451, 'Falta Transacciones.SecuenciaComprobante (202612011000).', 1;

BEGIN TRANSACTION;
-- Bloqueo exclusivo: ninguna numeración concurrente durante la conversión.
DECLARE @filas int = (SELECT COUNT(*) FROM Transacciones.SecuenciaComprobante WITH (TABLOCKX, HOLDLOCK));
IF EXISTS (SELECT 1 FROM Transacciones.SecuenciaComprobante WHERE DATALENGTH(RTRIM(IdAgencia)) <> 3)
    THROW 57451, 'Hay agencias que no tienen tres caracteres; concilie los datos antes de convertir.', 1;

DECLARE @intercalacion sysname = (
    SELECT c.collation_name FROM sys.columns c
    WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante') AND c.name = N'IdAgencia'
);
-- COLLATE no admite el nombre entre corchetes: se valida que sea un identificador simple.
IF @intercalacion IS NULL
   OR @intercalacion COLLATE Latin1_General_100_BIN2 LIKE N'%[^A-Za-z0-9_]%'
   OR NOT EXISTS (SELECT 1 FROM sys.fn_helpcollations() WHERE name = @intercalacion)
    THROW 57451, 'La intercalación de IdAgencia no es válida.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
    WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante')
      AND c.name = N'IdAgencia' AND t.name = N'varchar' AND c.max_length = 3
)
BEGIN
    DECLARE @alterar nvarchar(400) = N'ALTER TABLE Transacciones.SecuenciaComprobante
        ALTER COLUMN IdAgencia varchar(3) COLLATE ' + @intercalacion + N' NOT NULL;';
    ALTER TABLE Transacciones.SecuenciaComprobante DROP CONSTRAINT PK_SecuenciaComprobante;
    EXEC sys.sp_executesql @alterar;
    ALTER TABLE Transacciones.SecuenciaComprobante
        ADD CONSTRAINT PK_SecuenciaComprobante PRIMARY KEY (IdAgencia, IdCanal);
END;
IF OBJECT_ID(N'Transacciones.CK_SecuenciaComprobante_Agencia', N'C') IS NULL
    ALTER TABLE Transacciones.SecuenciaComprobante WITH CHECK
        ADD CONSTRAINT CK_SecuenciaComprobante_Agencia CHECK (DATALENGTH(IdAgencia) = 3);

-- Resultado: varchar(3) NOT NULL con la intercalación previa, la misma clave primaria sobre
-- (IdAgencia, IdCanal), la restricción y las mismas filas.
IF NOT EXISTS (
       SELECT 1 FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
       WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante')
         AND c.name = N'IdAgencia' AND t.name = N'varchar' AND c.max_length = 3
         AND c.is_nullable = 0 AND c.collation_name = @intercalacion)
   OR (SELECT STRING_AGG(c.name, N',') WITHIN GROUP (ORDER BY ic.key_ordinal)
       FROM sys.key_constraints k
       JOIN sys.index_columns ic ON ic.object_id = k.parent_object_id AND ic.index_id = k.unique_index_id
       JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
       WHERE k.name = N'PK_SecuenciaComprobante' AND k.type = 'PK'
         AND k.parent_object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante')) IS DISTINCT FROM N'IdAgencia,IdCanal'
   OR OBJECT_ID(N'Transacciones.CK_SecuenciaComprobante_Agencia', N'C') IS NULL
   OR (SELECT COUNT(*) FROM Transacciones.SecuenciaComprobante) <> @filas
    THROW 57451, 'La conversión de SecuenciaComprobante quedó incompleta; no se confirma nada.', 1;
COMMIT;
