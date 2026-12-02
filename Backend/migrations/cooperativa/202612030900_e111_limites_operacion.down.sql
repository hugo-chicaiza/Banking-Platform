/* Solo fuera de producción. Se niega si hay límites registrados: son decisiones aprobadas
   (E0-08) que el autorizador de E7 aplica.
   Mismas garantías que la UP: sin transacción previa (57719), destino confirmado en
   SESSION_CONTEXT (57713) y CooperativaDB o laboratorio local autorizado (57718). */

-- Con XACT_ABORT apagado, el THROW no revierte la transacción de quien llama.
SET XACT_ABORT OFF;
IF @@TRANCOUNT > 0
    THROW 57719, N'Ejecute la reversión sin una transacción previa.', 1;

DECLARE @destino sysname = CONVERT(sysname, SESSION_CONTEXT(N'migration_database'));
IF @destino IS NULL OR @destino <> DB_NAME()
    THROW 57713, N'Confirme la base destino de la reversión.', 1;

-- Laboratorio local: autorizado en SESSION_CONTEXT, con _Lab en el nombre y fuera de Azure SQL.
DECLARE @autorizada bit = CASE
    WHEN DB_NAME() = N'CooperativaDB' THEN 1
    WHEN DB_NAME() LIKE N'%[_]Lab%'
         AND SERVERPROPERTY('EngineEdition') NOT IN (5, 8)
         AND CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')) = DB_NAME() THEN 1
    ELSE 0
END;
IF @autorizada = 0
    THROW 57718, N'Solo CooperativaDB o un laboratorio local autorizado explícitamente.', 1;

SET XACT_ABORT ON;
SET NOCOUNT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Parametros.LimiteOperacion', N'U') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Parametros.LimiteOperacion WITH (TABLOCKX, HOLDLOCK))
        THROW 57714, ''La reversión perdería límites operativos registrados.'', 1;');
    DROP TABLE Parametros.LimiteOperacion;
END;
COMMIT;
