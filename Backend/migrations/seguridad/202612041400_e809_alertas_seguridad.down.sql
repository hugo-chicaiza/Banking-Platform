/* Reversa de E8-09 (SeguridadDB). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Falta confirmar la base destino de E8-09.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57950,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;

 DELETE FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'AUD-REGLA-ALERTA';
 DELETE FROM Sistema.TareaEjecucion WHERE Codigo = 'AUD_EVALUAR_ALERTAS';
 DELETE FROM Sistema.Tarea WHERE Codigo = 'AUD_EVALUAR_ALERTAS';

 IF OBJECT_ID(N'Auditoria.trg_Alerta_Inmutable', N'TR') IS NOT NULL
     DROP TRIGGER Auditoria.trg_Alerta_Inmutable;
 IF OBJECT_ID(N'Auditoria.trg_AlertaEvento_NoEliminar', N'TR') IS NOT NULL
     DROP TRIGGER Auditoria.trg_AlertaEvento_NoEliminar;
 IF OBJECT_ID(N'Auditoria.trg_Alerta_NoEliminar', N'TR') IS NOT NULL
     DROP TRIGGER Auditoria.trg_Alerta_NoEliminar;

 IF OBJECT_ID(N'Auditoria.AlertaEvento', N'U') IS NOT NULL
     DROP TABLE Auditoria.AlertaEvento;
 IF OBJECT_ID(N'Auditoria.Alerta', N'U') IS NOT NULL
     DROP TABLE Auditoria.Alerta;
 IF OBJECT_ID(N'Auditoria.ReglaAlerta', N'U') IS NOT NULL
     DROP TABLE Auditoria.ReglaAlerta;

 DELETE t FROM Auditoria.TipoEvento t
 WHERE t.CodigoEvento IN ('AUD_ALERTA_LECTURA', 'AUD_ALERTA_REVISION', 'AUD_REGLA_ALERTA_ACTUALIZADA')
   AND NOT EXISTS (
       SELECT 1 FROM Auditoria.vw_Bitacora a
       WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = t.CodigoEvento
   );
 UPDATE Auditoria.TipoEvento SET Estado = 'I'
 WHERE CodigoEvento IN ('AUD_ALERTA_LECTURA', 'AUD_ALERTA_REVISION', 'AUD_REGLA_ALERTA_ACTUALIZADA');

COMMIT TRANSACTION;
