SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57711, 'Falta confirmar la base destino de E1-11.', 1;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.Codigo, 'parametros', 'Sensible', 1
FROM (VALUES ('PAR_FERIADO_EDITADO', 'parametros', 'Sensible'),
             ('PAR_LIMITE_REGISTRADO', 'parametros', 'Sensible')) v(Codigo,Modulo,Severidad)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.Codigo);
