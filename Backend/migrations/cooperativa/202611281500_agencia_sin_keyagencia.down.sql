/* Restaura la columna vacia (los valores retirados no se recuperan). Solo fuera de produccion. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57509, 'Falta confirmar la base destino (retiro de KeyAgencia).', 1;

BEGIN TRANSACTION;
IF COL_LENGTH('Organizacion.Agencia', 'KeyAgencia') IS NULL
    ALTER TABLE Organizacion.Agencia ADD KeyAgencia varchar(64) NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_Agencia_KeyAgencia' AND object_id = OBJECT_ID('Organizacion.Agencia'))
    EXEC (N'CREATE UNIQUE INDEX UX_Agencia_KeyAgencia ON Organizacion.Agencia (KeyAgencia) WHERE KeyAgencia IS NOT NULL;');
COMMIT TRANSACTION;
