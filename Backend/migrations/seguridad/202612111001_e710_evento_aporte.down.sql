SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57901, N'Confirme la base destino del evento E7-10.', 1;

-- Solo para el ensayo local, antes de habilitar VENT. CooperativaDB tiene
-- su propia cola de auditoría y debe verificarse antes de retirar el tipo.
IF DB_NAME() NOT LIKE N'%[_]Lab%'
   OR CONVERT(int, SERVERPROPERTY('EngineEdition')) IN (5,8)
   OR COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')),N'') <> DB_NAME()
    THROW 57901, N'Autorice explícitamente un laboratorio local para retirar el evento.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Auditoria.Auditoria WITH (UPDLOCK,HOLDLOCK)
           WHERE CodigoEvento IN ('CAJ_APORTE','CAJ_PAGO_REDENCION'))
   OR EXISTS (SELECT 1 FROM Auditoria.EventoPendiente WITH (UPDLOCK,HOLDLOCK)
              WHERE CodigoEvento IN ('CAJ_APORTE','CAJ_PAGO_REDENCION'))
   OR EXISTS (SELECT 1 FROM Auditoria.AuditoriaArchivo WITH (UPDLOCK,HOLDLOCK)
              WHERE CodigoEvento IN ('CAJ_APORTE','CAJ_PAGO_REDENCION'))
    THROW 57901, N'El evento tiene evidencia de auditoría y debe conservarse.', 1;

DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CAJ_APORTE','CAJ_PAGO_REDENCION') AND Modulo='caja'
  AND Severidad='Sensible' AND EnTransaccion=1;
COMMIT TRANSACTION;
