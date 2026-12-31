-- multientidad: una-vez
/* GOB-I03 (#1028) · Con valores programados, la clave foránea impide retirarlo. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;
DELETE FROM Parametros.Parametro WHERE Clave = 'GOB_APORTE_MINIMO_CARGOS';
