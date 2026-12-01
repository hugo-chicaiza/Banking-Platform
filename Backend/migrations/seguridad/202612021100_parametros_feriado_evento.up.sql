/* E1-11 (#368) · Evento de auditoría de los feriados (alta, edición y baja).
   PAR_FERIADO_EDITADO: módulo parametros, Sensible, EnTransaccion = 1 (se encola en la
   transacción que cambia el feriado y el calendario). Misma definición que la migración
   202611301630_parametros_e111 de la rama de E1-11, que no está aplicada; si se aplica
   después, su INSERT con NOT EXISTS no choca con esta fila.
   Sin tablas variables: el código va como literal y toma la intercalación de la columna. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57880, 'Confirme SeguridadDB antes de registrar el evento de feriados.', 1;

BEGIN TRANSACTION;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'PAR_FERIADO_EDITADO'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('PAR_FERIADO_EDITADO', 'parametros', 'Sensible', 1);

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'PAR_FERIADO_EDITADO' AND Modulo = 'parametros'
      AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A'
)
    THROW 57880, 'El evento de feriados existe con otra definicion.', 1;
COMMIT TRANSACTION;
