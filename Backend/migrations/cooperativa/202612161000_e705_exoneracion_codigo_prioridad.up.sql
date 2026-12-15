/* E7-05 (#402): Codigo y Prioridad de las reglas de exoneración. Idempotente.
   Menor Prioridad se evalúa primero; 100 conserva el comportamiento anterior
   (la especificidad subproducto > producto > tipo de cliente desempata).
   Las columnas se agregan en un lote y el índice en otro (EXEC) para que compile. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57351, N'Confirme la base destino de E7-05.', 1;
IF OBJECT_ID(N'Transacciones.ExoneracionComision', N'U') IS NULL
    THROW 57352, N'Falta Transacciones.ExoneracionComision (E1-12).', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Codigo') IS NULL
    ALTER TABLE Transacciones.ExoneracionComision ADD Codigo varchar(20) NULL;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Prioridad') IS NULL
    ALTER TABLE Transacciones.ExoneracionComision ADD Prioridad smallint NOT NULL
        CONSTRAINT DF_Exoneracion_Prioridad DEFAULT (100);
IF OBJECT_ID(N'Transacciones.CK_Exoneracion_Prioridad', N'C') IS NULL
    EXEC(N'ALTER TABLE Transacciones.ExoneracionComision ADD CONSTRAINT CK_Exoneracion_Prioridad
           CHECK (Prioridad > 0);');
IF OBJECT_ID(N'Transacciones.CK_Exoneracion_Codigo', N'C') IS NULL
    EXEC(N'ALTER TABLE Transacciones.ExoneracionComision ADD CONSTRAINT CK_Exoneracion_Codigo
           CHECK (Codigo IS NULL OR (LEN(Codigo) > 0 AND Codigo = UPPER(Codigo) COLLATE Latin1_General_100_BIN2));');
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Transacciones.ExoneracionComision')
               AND name = N'UX_ExoneracionComision_Codigo')
    EXEC(N'CREATE UNIQUE INDEX UX_ExoneracionComision_Codigo
           ON Transacciones.ExoneracionComision (Codigo) WHERE Codigo IS NOT NULL;');
COMMIT;
