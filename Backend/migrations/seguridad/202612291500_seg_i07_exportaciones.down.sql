-- multientidad: por-entidad
SET XACT_ABORT ON;
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58070, N'Confirme SeguridadDB como destino.', 1;
BEGIN TRANSACTION;
DECLARE @entidad smallint=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL OR @entidad<1 THROW 58072, N'Falta la entidad de la migración.', 1;

-- Conservar eventos, autorizaciones, reglas referenciadas e historial.
UPDATE Auditoria.ReglaAlerta SET Estado='I'
WHERE IdEntidad=@entidad AND Codigo IN ('SEG_EXPORT_APROBADA','SEG_EXPORT_RECHAZADA');
UPDATE Seguridad.TransaccionesInterfaz SET Estado='I' WHERE CodigoTransaccion='SEG-EXPORTAR';
COMMIT TRANSACTION;
