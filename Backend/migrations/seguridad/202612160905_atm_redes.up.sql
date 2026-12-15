/* E10-04 (#507) · Operación CON-RED-LIQUIDAR (siempre con aprobación, E0-08) y eventos de
   auditoría de redes de pago. CONTADOR, ADMIN y SUPERVISOR envían y aprueban (permiso
   con-plantilla-aprobar, la aprobación contable general); APROBADOR_ES_SOLICITANTE impide
   aprobar lo propio. Idempotente: se detiene si una fila existe con otra definición.
   Intercalaciones: las de las columnas reales (ver 202611302010). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58420, 'Confirme la base de seguridad (redes E10-04).', 1;
IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 58420, 'Faltan los catalogos de aprobaciones o auditoria.', 1;

BEGIN TRANSACTION;

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
     PermisoAprobacion, EsSensible, Estado)
SELECT 'CON-RED-LIQUIDAR', N'Aplicar liquidación de red de pago', 'Contabilidad', 'cooperativa',
       N'["ADMIN","CONTADOR","SUPERVISOR"]', 'con-plantilla-aprobar', 1, 'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'CON-RED-LIQUIDAR'
);
IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion = 'CON-RED-LIQUIDAR'
      AND Modulo = 'Contabilidad' AND BaseObjetivo = 'cooperativa'
      AND RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]'
      AND PermisoAprobacion = 'con-plantilla-aprobar' AND EsSensible = 1 AND Estado = 'A'
)
    THROW 58420, 'CON-RED-LIQUIDAR existe con otra definicion.', 1;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY,
    Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS,
    Severidad varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS,
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('RED_LIQUIDACION_IMPORTADA', 'atm', 'Sensible', 1),
    ('RED_LIQUIDACION_APLICADA', 'atm', 'Sensible', 1),
    ('RED_DIFERENCIA', 'atm', 'Sensible', 1);

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM @Eventos AS e
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento AS t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoEvento = e.CodigoEvento
);
IF EXISTS (
    SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion FROM @Eventos AS e
    EXCEPT
    SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
    FROM Auditoria.TipoEvento WHERE Estado = 'A'
)
    THROW 58420, 'Un evento de redes existe con otra definicion.', 1;

COMMIT TRANSACTION;
