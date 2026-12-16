# E9-09 #34 — cobro de cuotas

El cajero con acceso efectivo a `cre-pago` y alcance de agencia puede previsualizar y confirmar un débito de la cuenta del titular. La distribución usa la fecha contable y aplica cada importe a la cuota más antigua en el orden mora, interés, seguro, impuesto y capital. El cobro recalcula bajo bloqueo de crédito y cuotas. El núcleo SIS confirma el débito, el pago, el asiento y la auditoría en la misma transacción. Ante un reintento, conservar el `Idempotency-Key` original. El reverso del débito usa TRX-03 con las restricciones del crédito, del orden de pagos y de las garantías liberadas.

## Orden en SSMS

1. Verificar el [paquete consolidado E9](e9-paquete-migraciones-ssms.md) y la [reconstrucción histórica](e908-reconstruccion-historica-ssms.md). Para este seguimiento se requieren los bloques `1800` de CooperativaDB y `1801` de SeguridadDB. Aplicar los bloques base pendientes según la guía consolidada.
2. En CooperativaDB, establecer `SESSION_CONTEXT(N'migration_database')` a `CooperativaDB` y aplicar [202612071010_e909_estados_reverso](../migrations/cooperativa/202612071010_e909_estados_reverso.up.sql).
3. En SeguridadDB, establecer el mismo contexto con valor `SeguridadDB` y aplicar [202612071011_e909_certificado_cancelacion](../migrations/seguridad/202612071011_e909_certificado_cancelacion.up.sql).
4. Verificar el tipo `Pago_Credito` en SIS, la aprobación de la plantilla `CREDITO_PAGO` y las cuentas por rubro. El asiento debe debitar el total en `CONTRAPRODUCTO/CAPITAL` y acreditar el capital por banda, interés por cobrar, mora, seguro e impuestos según los importes aplicados.

Certificar en QA un débito parcial y su reintento, dos cobros simultáneos, el último pago con liberación, el certificado de cancelación y un reverso permitido. Cotejar el comprobante, los rubros y el asiento contra el mayor. La previsualización consulta el exigible y el reparto, sin reservar saldo ni registrar un pago. El certificado se emite con saldo de capital cero y fecha de cancelación y queda auditado.

El reverso restaura el estado guardado al aplicar los pagos nuevos. Los pagos históricos con ambas columnas nulas conservan el cálculo de estados previo. Si ya se liberaron garantías, el reverso queda bloqueado hasta resolver el respaldo correspondiente.

El cobro en efectivo reutiliza el depósito de ventanilla y luego aplica el pago SIS. La prevalidación devuelve las denominaciones que requieren serie. Envía las series con `piezas` en la misma solicitud del cobro. El reverso sigue el orden pago SIS y luego depósito por E7-08. [Contrato y orden de despliegue](E7-configuracion-desde-catalogos.md#impacto-en-e9-09-cobro-de-cuotas-en-efectivo).

**Permisos del cobro en efectivo (B26, 15/12/2026).** `POST /caja/jornadas/{idJornada}/pagos-credito` exige el rol CAJERO, `cre-pago` y `caj-deposito`. Hasta este cambio, `caj-deposito` no estaba asignado a ningún rol en `permisos.py` y la ruta no la podía usar nadie. Ahora se asigna solo a CAJERO, igual que los demás ingresos de efectivo de ventanilla (depósito, aporte), que solo exigen el rol. `cre-pago` se mantiene.

Asignación institucional en WorkOS, la hace el administrador del tenant: agregar el permiso `caj-deposito` al rol CAJERO, que ya debe tener `cre-pago`. Ningún otro rol lo recibe. Cambiar `permisos.py` no modifica el tenant. Además, la operación sigue sujeta a `FUNCION_CAJA_DEPOSITO`, a la configuración SIS del pago y a la agencia operativa.
