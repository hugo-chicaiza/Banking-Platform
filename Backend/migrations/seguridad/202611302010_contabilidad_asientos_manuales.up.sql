/* E4-04 (#383) · Aprobación de asientos manuales y de su reverso (E0-08), y eventos de
   auditoría del borrador. CONTADOR, ADMIN y SUPERVISOR envían y aprueban (permiso
   con-plantilla-aprobar, el mismo de CON-PLANTILLA y CON-MAPEO);
   APROBADOR_ES_SOLICITANTE impide aprobar lo propio.
   Idempotente: se detiene si una fila existente tiene otra definición.
   Las columnas de texto de las tablas variables declaran la intercalación de la columna
   real con la que se comparan (error 468 si no): CodigoTransaccion es
   Latin1_General_100_BIN2 (seguridad/202611180800); NombreTransaccion y las de
   Auditoria.TipoEvento usan la de la base, SQL_Latin1_General_CP1_CI_AS. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57841, 'Confirme la base de seguridad (asientos manuales E4-04).', 1;
IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57841, 'Faltan los catalogos de aprobaciones o auditoria.', 1;

BEGIN TRANSACTION;

DECLARE @Operaciones table (
    CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
    NombreTransaccion nvarchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS
);
INSERT INTO @Operaciones VALUES
    ('CON-ASIENTO-MANUAL', N'Contabilizar asiento manual'),
    ('CON-ASIENTO-REVERSO', N'Reversar asiento manual');

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
     PermisoAprobacion, EsSensible, Estado)
SELECT o.CodigoTransaccion, o.NombreTransaccion, 'Contabilidad', 'cooperativa',
       N'["ADMIN","CONTADOR","SUPERVISOR"]', 'con-plantilla-aprobar', 1, 'A'
FROM @Operaciones AS o
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz AS t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoTransaccion = o.CodigoTransaccion
);
IF EXISTS (
    SELECT 1 FROM @Operaciones AS o
    WHERE NOT EXISTS (
        SELECT 1 FROM Seguridad.TransaccionesInterfaz AS t
        WHERE t.CodigoTransaccion = o.CodigoTransaccion
          AND t.Modulo = 'Contabilidad' AND t.BaseObjetivo = 'cooperativa'
          AND t.RolesEjecucion = N'["ADMIN","CONTADOR","SUPERVISOR"]'
          AND t.PermisoAprobacion = 'con-plantilla-aprobar'
          AND t.EsSensible = 1 AND t.Estado = 'A'
    )
)
    THROW 57841, 'Una operacion de asientos manuales existe con otra definicion.', 1;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY,
    Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS,
    Severidad varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS,
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('CON_ASIENTO_MANUAL_ANULADO', 'contabilidad', 'Sensible', 1),
    ('CON_ASIENTO_MANUAL_CREADO', 'contabilidad', 'Sensible', 1),
    ('CON_ASIENTO_MANUAL_EDITADO', 'contabilidad', 'Sensible', 1);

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
    THROW 57841, 'Un evento de asientos manuales existe con otra definicion.', 1;

COMMIT TRANSACTION;
