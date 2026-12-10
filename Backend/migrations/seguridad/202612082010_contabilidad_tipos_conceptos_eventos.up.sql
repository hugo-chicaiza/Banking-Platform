/* E2-04 (#373) · Eventos de auditoría de tipos de asiento y conceptos contables
   (SeguridadDB): CON_TIPO_ASIENTO_EDITADO, CON_CONCEPTO_CREADO y CON_CONCEPTO_EDITADO.
   EnTransaccion = 1: la API los escribe en la bandeja dentro de la transacción del cambio
   (RegistroAuditado.confirmar), así que el cambio y su evento quedan juntos o ninguno.
   Repetible: MERGE ... VALUES (sin tablas variables). Al final comprueba que los tres
   queden activos con la definición esperada.
   Revertir: .down.sql (solo si no tienen registros en la bitácora). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57373, 'Confirme la base de seguridad (eventos E2-04).', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57373, 'Falta Auditoria.TipoEvento (202611191000).', 1;

BEGIN TRANSACTION;

MERGE Auditoria.TipoEvento WITH (HOLDLOCK) AS d
USING (VALUES
    ('CON_CONCEPTO_CREADO', 'contabilidad', 'Sensible', CAST(1 AS bit)),
    ('CON_CONCEPTO_EDITADO', 'contabilidad', 'Sensible', CAST(1 AS bit)),
    ('CON_TIPO_ASIENTO_EDITADO', 'contabilidad', 'Sensible', CAST(1 AS bit))
) AS o (CodigoEvento, Modulo, Severidad, EnTransaccion)
    ON d.CodigoEvento = o.CodigoEvento
WHEN MATCHED THEN
    UPDATE SET Modulo = o.Modulo, Severidad = o.Severidad, EnTransaccion = o.EnTransaccion
WHEN NOT MATCHED THEN
    INSERT (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES (o.CodigoEvento, o.Modulo, o.Severidad, o.EnTransaccion);

IF (
    SELECT COUNT(*) FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN (
            'CON_CONCEPTO_CREADO', 'CON_CONCEPTO_EDITADO', 'CON_TIPO_ASIENTO_EDITADO'
        )
        AND Modulo = 'contabilidad' AND Severidad = 'Sensible'
        AND EnTransaccion = 1 AND Estado = 'A'
) <> 3
    THROW 57373, 'Los eventos de E2-04 no quedaron con la definicion esperada.', 1;

COMMIT TRANSACTION;
