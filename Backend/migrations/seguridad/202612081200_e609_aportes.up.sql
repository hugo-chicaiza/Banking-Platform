SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57791,'Confirme la base destino de E6-09.',1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CTA-LIQUIDAR-APORTES'
      AND (Modulo<>'Cuentas' OR BaseObjetivo<>'cooperativa' OR RolesEjecucion<>N'["ADMIN","ASESOR"]'
           OR PermisoAprobacion<>'cuentas:aprobar' OR EsSensible<>1)
)
    THROW 57791,'La operación de liquidación existente es incompatible.',1;
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CTA-LIQUIDAR-APORTES')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
    VALUES ('CTA-LIQUIDAR-APORTES',N'Liquidar certificados de aportación','Cuentas','cooperativa',
            N'["ADMIN","ASESOR"]','cuentas:aprobar',1,'A');
UPDATE Seguridad.TransaccionesInterfaz SET Estado='A'
WHERE CodigoTransaccion='CTA-LIQUIDAR-APORTES' AND Estado='I';

INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.Codigo,v.Modulo,'Sensible',v.EnTransaccion
FROM (VALUES ('APO_APORTE_RECHAZADO_TOPE','cuentas',0),('APO_LIQUIDACION','cuentas',1),
             ('APO_REDENCION_PAGADA','cuentas',1),('CON_APROBACION_ESTADOS','contabilidad',1),
             ('APO_ASIGNACION_ANUAL','contabilidad',1)) AS v(Codigo,Modulo,EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento e WITH (UPDLOCK,HOLDLOCK) WHERE e.CodigoEvento=v.Codigo);
COMMIT TRANSACTION;
