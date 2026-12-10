/* E2-04 (#373) · Retira los eventos de tipos de asiento y conceptos contables, solo si
   no tienen registros en la bitácora. Revertir antes el código de E2-04. Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57373, 'Confirme la base de seguridad (eventos E2-04).', 1;

BEGIN TRANSACTION;

IF EXISTS (
    SELECT 1 FROM Auditoria.vw_Bitacora
    WHERE CodigoEvento IN (
        'CON_CONCEPTO_CREADO', 'CON_CONCEPTO_EDITADO', 'CON_TIPO_ASIENTO_EDITADO'
    )
)
    THROW 57373, 'Los eventos de E2-04 ya tienen registros en la bitacora.', 1;

DELETE FROM Auditoria.TipoEvento
WHERE CodigoEvento IN (
    'CON_CONCEPTO_CREADO', 'CON_CONCEPTO_EDITADO', 'CON_TIPO_ASIENTO_EDITADO'
);

COMMIT TRANSACTION;
