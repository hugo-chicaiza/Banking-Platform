/* Deja el grupo multientidad de Organizacion.LimiteSegmento bien escrito. Aplicada con
   sqlcmd sin -f 65001, la tilde llega mal y la tabla queda sin grupo valido. El valor se
   arma con NCHAR para no depender de como se lea el archivo. Solo toca la etiqueta:
   ni politicas ni datos. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57995, N'Confirme CooperativaDB como destino.', 1;

DECLARE @tabla int = OBJECT_ID(N'Organizacion.LimiteSegmento', N'U');
DECLARE @grupo nvarchar(20) = N'Com' + NCHAR(250) + N'n';
IF @tabla IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.extended_properties
               WHERE class = 1 AND major_id = @tabla AND minor_id = 0
                 AND name = N'multientidad')
        EXEC sys.sp_updateextendedproperty @name = N'multientidad', @value = @grupo,
            @level0type = N'SCHEMA', @level0name = N'Organizacion',
            @level1type = N'TABLE', @level1name = N'LimiteSegmento';
    ELSE
        EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = @grupo,
            @level0type = N'SCHEMA', @level0name = N'Organizacion',
            @level1type = N'TABLE', @level1name = N'LimiteSegmento';
END;
