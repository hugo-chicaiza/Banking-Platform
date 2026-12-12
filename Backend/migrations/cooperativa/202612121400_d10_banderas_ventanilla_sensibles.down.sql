/* Reversion de 202612121400_d10_banderas_ventanilla_sensibles. Solo fuera de produccion.
   Devuelve EsSensible=0 unicamente a las cinco banderas de ventanilla.
   Se detiene sin tocar nada si:
   - 57234: alguna tiene un valor registrado por una solicitud aprobada (IdSolicitud):
     la bandera ya se opero con aprobacion independiente y quitarla abriria la
     configuracion a una sola persona;
   - 57235: alguna tiene un valor programado para despues de hoy: quedaria vigente sin
     la aprobacion que exigio su registro.
   Las solicitudes PAR-EDITAR abiertas sobre estas claves quedan desactualizadas (la
   version de la definicion cambia) y no se aplican. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57233, N'Confirme la base destino de la reversion de D10 (banderas sensibles).', 1;

DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

BEGIN TRANSACTION;
-- Bloquea las cinco definiciones como la API de parametros antes de decidir.
DECLARE @Bloqueo int = (
    SELECT COUNT(*) FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO'));
IF EXISTS (
    SELECT 1
    FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
      AND v.IdSolicitud IS NOT NULL)
    THROW 57234, N'Las banderas de ventanilla ya tienen valores aprobados: no se revierte su sensibilidad.', 1;
IF EXISTS (
    SELECT 1
    FROM Parametros.ParametroValor v
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                      'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
      AND v.Estado = 'A' AND v.VigenciaDesde > @Hoy)
    THROW 57235, N'Hay valores programados a futuro en las banderas de ventanilla: no se revierte su sensibilidad.', 1;

UPDATE p SET EsSensible = 0
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_PAGO_REDENCION',
                  'FUNCION_CAJA_RETIRO', 'FUNCION_TRANSACCION_REVERSO')
  AND p.EsSensible = 1;
COMMIT TRANSACTION;
