/* Alarma de integridad en cuadres de ATM (SeguridadDB): operación ATM-CUADRE-REINGRESO,
   evento ATM_CUADRE_REINGRESO y regla de alerta ATM_CUADRE_ALARMA_INTEGRIDAD.
   RolesEjecucion: ADMIN y SUPERVISOR (quienes tienen atm-operar para abrir/arquear hoy).
   PermisoAprobacion: atm-aprobar-alerta. Idempotente. Reversión: .down.sql. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58430, 'Confirme la base de seguridad (alarma integridad ATM).', 1;
IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 58430, 'Faltan los catalogos de aprobaciones o auditoria.', 1;

BEGIN TRANSACTION;

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
     PermisoAprobacion, EsSensible, Estado)
SELECT 'ATM-CUADRE-REINGRESO', N'Reingreso de cuadre de ATM con alerta de integridad',
       'ATM', 'cooperativa', N'["ADMIN","SUPERVISOR"]', 'atm-aprobar-alerta', 1, 'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'ATM-CUADRE-REINGRESO'
);
IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion = 'ATM-CUADRE-REINGRESO'
      AND Modulo = 'ATM' AND BaseObjetivo = 'cooperativa'
      AND RolesEjecucion = N'["ADMIN","SUPERVISOR"]'
      AND PermisoAprobacion = 'atm-aprobar-alerta' AND EsSensible = 1 AND Estado = 'A'
)
    THROW 58430, 'ATM-CUADRE-REINGRESO existe con otra definicion.', 1;

DECLARE @Eventos table (
    CodigoEvento varchar(100) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY,
    Modulo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS,
    Severidad varchar(12) COLLATE SQL_Latin1_General_CP1_CI_AS,
    EnTransaccion bit
);
INSERT INTO @Eventos VALUES
    ('ATM_CUADRE_REINGRESO', 'atm', 'Sensible', 1);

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
    THROW 58430, 'El evento ATM_CUADRE_REINGRESO existe con otra definicion.', 1;

IF OBJECT_ID(N'Auditoria.ReglaAlerta', N'U') IS NOT NULL
    INSERT Auditoria.ReglaAlerta (
        Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
        CantidadMinima, VentanaMinutos, AgruparPor, Estado
    )
    SELECT 'ATM_CUADRE_ALARMA_INTEGRIDAD',
           N'Alarma de integridad en cuadre de ATM',
           N'Alerta cuando el conteo fisico declarado en el arqueo difiere del saldo real en gavetas.',
           'ATM_CUADRE', 'Exitoso', N'estado=ALERTA_INTEGRIDAD', 1, 60, 'Ninguno', 'A'
    WHERE NOT EXISTS (
        SELECT 1 FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK)
        WHERE Codigo = 'ATM_CUADRE_ALARMA_INTEGRIDAD'
    );

COMMIT TRANSACTION;
