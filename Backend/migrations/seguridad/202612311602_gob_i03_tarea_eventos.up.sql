-- multientidad: una-vez
/* GOB-I03 (#1027) · Tarea del aporte automático, operación de reverso y eventos de auditoría.
   La tarea nace inactiva. Antes de activarla: apruebe la plantilla APORTE_DESDE_AHORRO. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT v.Codigo, v.Modulo, 'Sensible', v.EnTransaccion
FROM (VALUES ('CTA_APORTE_AUTORIZACION', 'cuentas', 1), ('CTA_APORTE_VERIFICACION', 'cuentas', 1),
             ('CTA_APORTE_SUSPENSION', 'cuentas', 1), ('CTA_APORTE_AUTOMATICO', 'cuentas', 1),
             ('CTA_APORTE_NO_COBRADO', 'cuentas', 1), ('CTA_APORTE_REVERSADO', 'cuentas', 1)
     ) AS v(Codigo, Modulo, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento AS e WITH (UPDLOCK, HOLDLOCK)
                  WHERE e.CodigoEvento = v.Codigo COLLATE DATABASE_DEFAULT);
-- La reversa conserva inactivo lo que tiene historial
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE Estado = 'I' AND CodigoEvento IN ('CTA_APORTE_AUTORIZACION', 'CTA_APORTE_VERIFICACION', 'CTA_APORTE_SUSPENSION',
                       'CTA_APORTE_AUTOMATICO', 'CTA_APORTE_NO_COBRADO', 'CTA_APORTE_REVERSADO');

IF EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
           WHERE CodigoTransaccion = 'CTA-REVERSAR-APORTE'
             AND (Modulo <> 'Cuentas' OR BaseObjetivo <> 'cooperativa'
                  OR RolesEjecucion <> N'["ADMIN","ASESOR"]'
                  OR PermisoAprobacion <> 'cuentas:aprobar' OR EsSensible <> 1))
    THROW 57995, N'La operación CTA-REVERSAR-APORTE existente es incompatible.', 1;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
SELECT 'CTA-REVERSAR-APORTE', N'Reversar un aporte automático', 'Cuentas', 'cooperativa',
       N'["ADMIN","ASESOR"]', 'cuentas:aprobar', 1, 'A'
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz
                  WHERE CodigoTransaccion = 'CTA-REVERSAR-APORTE');
UPDATE Seguridad.TransaccionesInterfaz SET Estado = 'A'
WHERE CodigoTransaccion = 'CTA-REVERSAR-APORTE' AND Estado = 'I';

INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
SELECT v.Codigo, v.Descripcion, 'Cuentas', 'diaria 01:05', 0, 1440, 'I'
FROM (VALUES ('CTA_APORTE_AUTOMATICO', N'Cobra de ahorros los aportes autorizados por el cliente')
     ) AS v(Codigo, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Sistema.Tarea AS t WITH (UPDLOCK, HOLDLOCK)
                  WHERE t.Codigo = v.Codigo COLLATE DATABASE_DEFAULT);
COMMIT TRANSACTION;
