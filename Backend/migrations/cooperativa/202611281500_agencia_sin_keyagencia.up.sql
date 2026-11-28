/* Organizacion.Agencia deja de guardar KeyAgencia (organizacion de WorkOS por agencia).
   La agencia del usuario sale de Organizacion.Usuarios.AgenciaID; la columna ya no se usa.
   Idempotente: la base de desarrollo ya la retiro a mano. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57509, 'Falta confirmar la base destino (retiro de KeyAgencia).', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_Agencia_KeyAgencia' AND object_id = OBJECT_ID('Organizacion.Agencia'))
    DROP INDEX UX_Agencia_KeyAgencia ON Organizacion.Agencia;
IF COL_LENGTH('Organizacion.Agencia', 'KeyAgencia') IS NOT NULL
    ALTER TABLE Organizacion.Agencia DROP COLUMN KeyAgencia;
COMMIT TRANSACTION;
