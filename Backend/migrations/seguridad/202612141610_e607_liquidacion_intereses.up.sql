SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57730, 'Confirme la base destino de E6-07.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CTA-LIQ-INTERES'
      AND (Modulo<>'Cuentas' OR BaseObjetivo<>'cooperativa'
           OR RolesEjecucion<>N'["ADMIN","ASESOR"]'
           OR PermisoAprobacion<>'cuentas:aprobar' OR EsSensible<>1 OR Estado<>'A')
)
    THROW 57730, 'La operación de liquidación de intereses existente es incompatible.',1;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
SELECT 'CTA-LIQ-INTERES',N'Liquidar intereses antes del cierre','Cuentas','cooperativa',
       N'["ADMIN","ASESOR"]','cuentas:aprobar',1,'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion='CTA-LIQ-INTERES'
);
COMMIT TRANSACTION;
