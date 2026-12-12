/* D10 · PAR-CANCELAR: la cancelacion de un valor futuro de un parametro sensible pasa por
   E0-08. ADMIN solicita (DELETE /parametros/{clave}/valores/{id} responde 202) y otra
   persona con parametros:aprobar aprueba; las mismas reglas de PAR-EDITAR.
   Reutiliza el evento PAR_VALOR_CANCELADO (ya catalogado) y el permiso existente.
   Idempotente: no hace nada si la fila ya existe con la misma definicion y se detiene si
   existe con otra. Compara con literales y sin tablas variables: la intercalacion de
   CodigoTransaccion varia entre bases (BIN2 en la migracion, CI_AS en copias antiguas). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57240, 'Confirme la base de seguridad (D10 PAR-CANCELAR).', 1;
IF OBJECT_ID(N'Seguridad.TransaccionesInterfaz', N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57240, 'Faltan los catalogos de aprobaciones o auditoria.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'PAR_VALOR_CANCELADO' AND Modulo = 'parametros' AND Estado = 'A'
)
    THROW 57241, 'Falta el evento PAR_VALOR_CANCELADO; aplique antes las migraciones de E1-10.', 1;

INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
     PermisoAprobacion, EsSensible, Estado)
SELECT 'PAR-CANCELAR', N'Cancelar valores programados de parametros', 'Parametros',
       'cooperativa', N'["ADMIN"]', 'parametros:aprobar', 1, 'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'PAR-CANCELAR'
);
IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz
    WHERE CodigoTransaccion = 'PAR-CANCELAR' AND Modulo = 'Parametros'
      AND BaseObjetivo = 'cooperativa' AND RolesEjecucion = N'["ADMIN"]'
      AND PermisoAprobacion = 'parametros:aprobar' AND EsSensible = 1 AND Estado = 'A'
)
    THROW 57241, 'PAR-CANCELAR existe con otra definicion; no se modifico.', 1;
COMMIT TRANSACTION;
