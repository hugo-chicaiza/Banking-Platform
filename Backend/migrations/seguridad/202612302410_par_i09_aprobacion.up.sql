/* PAR-I09.2 (#895) · Una segunda persona aprueba el corte de la absorción (E0-08), con el
   mismo permiso de los asientos manuales. Idempotente. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57955, 'Confirme la base de seguridad (absorcion PAR-I09).', 1;
IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
    THROW 57955, 'Falta el catalogo de aprobaciones.', 1;

BEGIN TRANSACTION;
-- La reversa la deja desactivada si ya tenía solicitudes
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion = 'PAR-ABSORCION' AND Estado = 'I';

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
     PermisoAprobacion, EsSensible, Estado)
SELECT 'PAR-ABSORCION', N'Absorber otra entidad', 'Sistema', 'cooperativa',
       N'["ADMIN","CONTADOR"]', 'con-plantilla-aprobar', 1, 'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'PAR-ABSORCION');
IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion = 'PAR-ABSORCION' AND BaseObjetivo = 'cooperativa'
      AND RolesEjecucion = N'["ADMIN","CONTADOR"]'
      AND PermisoAprobacion = 'con-plantilla-aprobar' AND Estado = 'A')
    THROW 57955, 'La operacion de absorcion existe con otra definicion.', 1;
COMMIT TRANSACTION;
