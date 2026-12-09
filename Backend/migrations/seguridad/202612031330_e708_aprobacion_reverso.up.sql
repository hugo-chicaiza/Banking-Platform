SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57728, 'Confirme SeguridadDB para E7-08.', 1;
BEGIN TRANSACTION;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion)
SELECT 'TRX-REVERSAR',N'Aprobar reverso de transaccion','Transacciones','cooperativa',
       N'["CAJERO","SUPERVISOR"]','trx-aprobar-reverso'
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK)
                  WHERE CodigoTransaccion='TRX-REVERSAR');
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento,e.Modulo,e.Severidad,e.EnTransaccion FROM (VALUES
    ('TRX_REVERSO_SOLICITADO', 'transacciones', 'Sensible', 1),
    ('TRX_REVERSO_APLICADO', 'transacciones', 'Sensible', 1)
) e(CodigoEvento,Modulo,Severidad,EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK,HOLDLOCK)
                  WHERE t.CodigoEvento=e.CodigoEvento);
COMMIT TRANSACTION;
