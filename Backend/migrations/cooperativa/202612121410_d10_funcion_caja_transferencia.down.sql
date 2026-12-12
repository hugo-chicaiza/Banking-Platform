/* Reversion de 202612121410_d10_funcion_caja_transferencia. Solo fuera de produccion.
   Retira la clave y su valor inicial unicamente si nunca cambio (un solo valor global
   'false' desde 2026-01-01, creado por la migracion). Si tiene otros valores se detiene
   (57239) sin tocar nada. Sin la clave el backend rechaza toda transferencia en
   ventanilla (404 FUNCION_NO_DISPONIBLE). Antes exige la constancia de SeguridadDB (57243). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57238, N'Confirme la base destino de la reversion de D10 (bandera de transferencias).', 1;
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
DECLARE @Clave varchar(60) = 'FUNCION_CAJA_TRANSFERENCIA';
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1
    FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
    JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK) ON v.IdParametro = p.IdParametro
    WHERE p.Clave = @Clave
      AND NOT (v.Valor = 'false' AND v.IdAgencia IS NULL AND v.CreadoPor IS NULL
               AND v.IdSolicitud IS NULL AND v.VigenciaDesde = '20260101' AND v.Estado = 'A'))
    THROW 57239, N'FUNCION_CAJA_TRANSFERENCIA tiene valores institucionales: no se revierte.', 1;
DELETE v
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave = @Clave;
DELETE FROM Parametros.Parametro WHERE Clave = @Clave;
COMMIT TRANSACTION;
