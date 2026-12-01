-- Run in the matching isolated QA database. Replace all placeholders.
SET NOCOUNT ON;
DECLARE @cuenta int = 0, @apertura varchar(64) = '', @anulacion varchar(64) = '';
SELECT IdCuenta, IdAgencia, Estado, Saldo, SaldoRetenido
FROM Cuentas.Cuenta WHERE IdCuenta = @cuenta;
SELECT IdEvento, CodigoEvento, Enviado, Intentos,
       JSON_VALUE(Contenido,'$.correlacion') AS TraceId
FROM Auditoria.EventoPendiente
WHERE CodigoEvento IN ('CTA_APERTURA','CTA_ANULACION')
  AND JSON_VALUE(Contenido,'$.correlacion') IN (@apertura,@anulacion);
