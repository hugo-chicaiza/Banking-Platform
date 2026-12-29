-- multientidad: una-vez
/* PAR-I06: eventos de auditoria y tarea del aviso de fin de encargo. Repetible. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58060, N'Confirme SeguridadDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('ORG_ORGANIGRAMA_CONSULTA', 'seguridad', 'Informativo', 0),
             ('ORG_UNIDAD_CREADA', 'seguridad', 'Sensible', 1),
             ('ORG_UNIDAD_EDITADA', 'seguridad', 'Sensible', 1),
             ('ORG_CARGO_CREADO', 'seguridad', 'Sensible', 1),
             ('ORG_CARGO_EDITADO', 'seguridad', 'Sensible', 1),
             ('ORG_OCUPACION_CREADA', 'seguridad', 'Sensible', 1),
             ('ORG_OCUPACION_CERRADA', 'seguridad', 'Sensible', 1),
             ('ORG_ENCARGO_CONSULTA', 'seguridad', 'Informativo', 0),
             ('ORG_ENCARGO_SOLICITADO', 'seguridad', 'Seguridad', 1),
             ('ORG_ENCARGO_CREADO', 'seguridad', 'Seguridad', 1),
             ('ORG_ENCARGO_REVOCADO', 'seguridad', 'Seguridad', 1),
             ('ORG_ENCARGO_FINALIZADO', 'seguridad', 'Seguridad', 0))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);

IF NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = 'ORG_ENCARGO_FIN')
    INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin)
    VALUES ('ORG_ENCARGO_FIN', N'Aviso de encargos temporales terminados', 'Organizacion', 'diaria', 1, 1500);
/* Alta de encargos por la cola E0-08: la aprueba un segundo administrador */
IF NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
               WHERE CodigoTransaccion = 'ORG-ENCARGO')
    INSERT Seguridad.TransaccionesInterfaz
        (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
    VALUES ('ORG-ENCARGO', N'Registrar un encargo temporal', 'Organizacion', 'seguridad',
            N'["ADMIN"]', 'encargos:aprobar', 1, 'A');
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A' WHERE CodigoTransaccion = 'ORG-ENCARGO' AND Estado <> 'A';

/* Tras una reversion con uso quedaron desactivados */
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE (CodigoEvento LIKE 'ORG[_]ENCARGO[_]%' OR CodigoEvento LIKE 'ORG[_]UNIDAD[_]%'
       OR CodigoEvento LIKE 'ORG[_]CARGO[_]%' OR CodigoEvento LIKE 'ORG[_]OCUPACION[_]%'
       OR CodigoEvento = 'ORG_ORGANIGRAMA_CONSULTA') AND Estado <> 'A';
UPDATE Sistema.Tarea SET Estado = 'A' WHERE Codigo = 'ORG_ENCARGO_FIN' AND Estado <> 'A';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
