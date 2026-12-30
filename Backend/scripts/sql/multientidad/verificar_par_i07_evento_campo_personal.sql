IF DB_NAME()<>N'SeguridadDB'
    THROW 57994, N'Seleccione SeguridadDB para verificar PAR-I07.', 1;

SELECT CodigoEvento, Modulo, Severidad, EnTransaccion, Estado
FROM Auditoria.TipoEvento
WHERE CodigoEvento = 'PAR_CAMPO_PERSONAL_REVELADO';

IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento = 'PAR_CAMPO_PERSONAL_REVELADO' AND Modulo = 'parametros'
      AND Severidad = 'Sensible' AND EnTransaccion = 1 AND Estado = 'A'
)
    THROW 57994, N'Falta el evento activo, sensible y transaccional de PAR-I07.', 1;
