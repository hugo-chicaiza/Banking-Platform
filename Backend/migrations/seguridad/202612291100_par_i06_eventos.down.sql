-- multientidad: una-vez
/* Reversion de los eventos y la tarea de PAR-I06. Repetible. */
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

/* Lo ya usado no se borra: se desactiva. Con el aislamiento activo, la bitacora, las
   solicitudes y las ejecuciones de otra cooperativa no se ven: no se borra nada. */
IF NOT EXISTS (SELECT 1 FROM sys.security_policies WHERE is_enabled = 1)
BEGIN
    IF NOT EXISTS (SELECT 1 FROM Sistema.TareaEjecucion WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = 'ORG_ENCARGO_FIN')
        AND NOT EXISTS (SELECT 1 FROM Sistema.TareaEntidad WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = 'ORG_ENCARGO_FIN')
        DELETE FROM Sistema.Tarea WHERE Codigo = 'ORG_ENCARGO_FIN';

    IF NOT EXISTS (SELECT 1 FROM Seguridad.SolicitudAprobacion WITH (UPDLOCK, HOLDLOCK)
                   WHERE CodigoTransaccion = 'ORG-ENCARGO')
        DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'ORG-ENCARGO';

    DELETE t FROM Auditoria.TipoEvento AS t
    WHERE (t.CodigoEvento LIKE 'ORG[_]ENCARGO[_]%' OR t.CodigoEvento LIKE 'ORG[_]UNIDAD[_]%'
           OR t.CodigoEvento LIKE 'ORG[_]CARGO[_]%' OR t.CodigoEvento LIKE 'ORG[_]OCUPACION[_]%'
           OR t.CodigoEvento = 'ORG_ORGANIGRAMA_CONSULTA')
      AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora AS a
                      WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento);
END;
UPDATE Sistema.Tarea SET Estado = 'I' WHERE Codigo = 'ORG_ENCARGO_FIN';
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'I' WHERE CodigoTransaccion = 'ORG-ENCARGO';

UPDATE Auditoria.TipoEvento SET Estado = 'I'
WHERE CodigoEvento LIKE 'ORG[_]ENCARGO[_]%' OR CodigoEvento LIKE 'ORG[_]UNIDAD[_]%'
   OR CodigoEvento LIKE 'ORG[_]CARGO[_]%' OR CodigoEvento LIKE 'ORG[_]OCUPACION[_]%'
   OR CodigoEvento = 'ORG_ORGANIGRAMA_CONSULTA';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
