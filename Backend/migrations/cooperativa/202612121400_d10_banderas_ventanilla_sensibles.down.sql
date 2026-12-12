/* Reversion de 202612121400_d10_banderas_ventanilla_sensibles. Solo fuera de produccion.
   Devuelve EsSensible=0 unicamente a las cinco banderas de ventanilla.
   Se detiene sin tocar nada si:
   - 57234: alguna tiene un valor registrado por una solicitud aprobada (IdSolicitud):
     la bandera ya se opero con aprobacion independiente y quitarla abriria la
     configuracion a una sola persona;
   - 57235: alguna tiene un valor programado para despues de hoy: quedaria vigente sin
     la aprobacion que exigio su registro.
   Antes exige la constancia de SeguridadDB (57243). Si aun asi quedara una solicitud
   abierta, no se aplicaria (la version de la definicion cambia): es una defensa, no el
   mecanismo de reversion. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57233, N'Confirme la base destino de la reversion de D10 (banderas sensibles).', 1;
/* Precondicion obligatoria: constancia de SeguridadDB sin solicitudes en curso y con PAR-EDITAR
   y PAR-CANCELAR congeladas (scripts/sql/d10/reversion_congelar_seguridad.sql, CONSTANCIA),
   emitida hace menos de 60 minutos. Esta base no puede consultar SeguridadDB: se comprueba la
   forma y la antiguedad de la constancia (con 5 minutos de tolerancia entre los relojes de
   las dos bases); el congelamiento impide solicitudes nuevas. */
DECLARE @Constancia nvarchar(100) = CONVERT(nvarchar(100), SESSION_CONTEXT(N'd10_constancia_seguridad'));
DECLARE @Emitida datetime2(0) = TRY_CONVERT(datetime2(0), SUBSTRING(@Constancia, 5, 19), 126);
IF @Constancia IS NULL OR @Constancia NOT LIKE N'D10|____-__-__T__:__:__|%' OR @Emitida IS NULL
   OR DATEDIFF(second, @Emitida, SYSUTCDATETIME()) NOT BETWEEN -300 AND 3600
    THROW 57243, N'Falta la constancia de SeguridadDB emitida hace menos de 60 minutos: congele PAR-EDITAR y PAR-CANCELAR y resuelva las solicitudes en curso (reversion_congelar_seguridad.sql) antes de revertir.', 1;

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
