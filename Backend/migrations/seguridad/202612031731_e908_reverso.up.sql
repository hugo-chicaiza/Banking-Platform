SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57685, 'Confirme SeguridadDB para reversos de crédito.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CRE-REVERSO' AND
       (BaseObjetivo<>'cooperativa' OR RolesEjecucion<>N'["SUPERVISOR"]'
        OR PermisoAprobacion<>'cre-desembolsar:reversar' OR EsSensible<>1)
)
    THROW 57685, 'El catálogo de reversos de crédito es incompatible.', 1;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
SELECT 'CRE-REVERSO',N'Reversar desembolso','Creditos','cooperativa',
       N'["SUPERVISOR"]','cre-desembolsar:reversar',1,'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CRE-REVERSO'
);
COMMIT TRANSACTION;
