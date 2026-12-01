/* CON-03 eliminar · Evento de auditoría de la baja física de una cuenta contable.
   Igual que CON_CUENTA_CREADA, CON_CUENTA_EDITADA y CON_CUENTA_ESTADO: módulo
   contabilidad, Sensible y EnTransaccion = 1 (el éxito se encola con el DELETE).
   Sin tablas variables: el código va como literal y toma la intercalación de la columna. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57724, 'Confirme SeguridadDB antes de registrar el evento de baja de cuentas.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'CON_CUENTA_ELIMINADA'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('CON_CUENTA_ELIMINADA', 'contabilidad', 'Sensible', 1);

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'CON_CUENTA_ELIMINADA' AND Modulo = 'contabilidad'
      AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A'
)
    THROW 57724, 'El evento de baja de cuentas existe con otra definicion.', 1;
COMMIT TRANSACTION;
