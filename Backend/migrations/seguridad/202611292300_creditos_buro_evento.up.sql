SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57501, 'Falta confirmar la base Seguridad para E9-03.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57501, 'Falta el catalogo Auditoria.TipoEvento para E9-03.', 1;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT 'CRE_BURO_CONSULTADO', 'creditos', 'Sensible', 1
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_BURO_CONSULTADO'
);
