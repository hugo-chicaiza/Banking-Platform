# E9-09 #34 — cobro de cuotas

El cajero con acceso efectivo a `cre-pago` y alcance de agencia puede previsualizar y confirmar un débito de la cuenta del titular. La distribución usa la fecha contable y aplica cada importe a la cuota más antigua en el orden mora, interés, seguro, impuesto y capital. El cobro recalcula bajo bloqueo de crédito y cuotas. El núcleo SIS confirma el débito, el pago, el asiento y la auditoría en la misma transacción. Ante un reintento, conservar el `Idempotency-Key` original. El reverso del débito usa TRX-03 con las restricciones del crédito, del orden de pagos y de las garantías liberadas.

## Orden en SSMS

1. Verificar E9-08 según [el orden del desembolso](e908-migracion-base.md). Confirmar que existen los saldos de cuota y la tabla base `Credito.CreditoCuotaMora`. Las tareas programadas de E9-11 pueden permanecer inactivas.
2. En CooperativaDB, establecer `SESSION_CONTEXT(N'migration_database')` a `CooperativaDB` y aplicar [202612031800_e909_pagos](../migrations/cooperativa/202612031800_e909_pagos.up.sql).
3. En SeguridadDB, establecer el mismo contexto con valor `SeguridadDB` y aplicar [202612031801_e909_pagos](../migrations/seguridad/202612031801_e909_pagos.up.sql).
4. Verificar el tipo `Pago_Credito` en el canal SIS. Aprobar la plantilla `CREDITO_PAGO` por E4-03 y verificar las cuentas por rubro. El asiento debe debitar el total en `CONTRAPRODUCTO/CAPITAL` y acreditar el capital por banda, interés por cobrar, mora, seguro e impuestos según los importes aplicados. Las migraciones de esquema no activan plantillas contables.

Certificar en QA un débito parcial y su reintento, dos cobros simultáneos, el último pago con liberación, el certificado de cancelación y un reverso permitido. Cotejar el comprobante, los rubros y el asiento contra el mayor. La previsualización consulta el exigible y el reparto, sin reservar saldo ni registrar un pago. El certificado se emite con saldo de capital cero y fecha de cancelación y queda auditado.

El reverso restaura el estado guardado al aplicar el pago. Los pagos históricos sin ese dato requieren conciliación antes de reversarse. Si ya se liberaron garantías, el reverso queda bloqueado hasta resolver el respaldo correspondiente.

El cobro en efectivo requiere el tipo y movimiento de ventanilla aprobados y la plantilla contable de efectivo con sus cuentas por rubro. Queda pendiente la certificación financiera integral.
