SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57190, 'Falta confirmar la base destino.', 1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.CodigoEvento, v.Modulo, v.Severidad, v.EnTransaccion
FROM (VALUES ('CON_CALENDARIO_GENERADO', 'contabilidad', 'Sensible', 1))
     v(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = 'CON_CALENDARIO_GENERADO');
INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
SELECT v.Codigo, v.Descripcion, v.Modulo, v.Programacion, v.PermiteManual, v.VentanaEsperadaMin
FROM (VALUES ('CON_AVISO_CALENDARIO', N'Comprueba la cobertura del calendario siguiente',
       'Contabilidad', N'Diaria', 0, 1440))
     v(Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK)
                  WHERE Codigo = 'CON_AVISO_CALENDARIO');
COMMIT TRANSACTION;
