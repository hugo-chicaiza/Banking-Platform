# E7 · Estado real de la épica (auditoría del 11-12-2026)

> Instantánea del 11-12-2026. Consulta el estado vigente en la [matriz de habilitación](E7-matriz-habilitacion.md) y los criterios de E7-14 y E7-15 en la [auditoría de fase 6](E7-interbancarias-fase6.md).

Fuente de verdad: `origin/develop` en `f02df858`. Criterios tomados de los issues #43, #51, #53, #60, #61, #63, #64, #65 y #401 a #411. Las ramas locales de E7 están integradas en `develop`, incluida `feat/e7-08-reverso-transacciones` (`18ba30d0`). Hay tres excepciones con commits propios, y su contenido ya está superado en `develop`: `feat/e7-autorizacion-monetaria`, `feat/e7-catalogo-reverso-retiro` y `fix/e7-exoneraciones-prioridad`. El frontend se revisó en `banking-platform-front` `origin/develop` (`60a733a`).

## Matriz

| Historia | Backend | Frontend | Evidencia | Pendiente o bloqueo | Estado |
| --- | --- | --- | --- | --- | --- |
| E7-01 #401 Núcleo | Completo | No aplica (sin ruta propia) | `transacciones/nucleo.py`, PR #622 y #696, `test_e701_*` | — | Completa |
| E7-02 #51 Jornada y dotación | Completo | Apertura, solicitud y confirmación de dotación | PR #557 y #679, `caja/dotaciones.py`, `horario.py`, `test_e702_*` | Horarios institucionales y activación de la función (operativo) | Completa |
| E7-03 #60 Depósito | Completo: tercero, origen de fondos, excedente, series | `DepositoPage`, series | `persona_ventanilla.py`, `excedenteLimiteEfectivo`, PR #659 y #693 | Verificar en el front el aviso «activa la cuenta» y la devolución del excedente. Cerrar el issue tras el QA | Parcial (QA) |
| E7-04 #61 Retiro | Completo | `RetiroPage` | PR #622 y #607, `test_caj11.py` | El front debe enviar el desglose en jornadas trazadas (`422 DESGLOSE_REQUERIDO`, de E7-08) | Completa (backend) |
| E7-05 #402 Comisiones | Completo con bandera de impuesto | Muestra la comisión | PR #681, `impuesto_comision.py`, `test_e705_*` | D-18: el contador confirma si aplica el IVA. Sin dato responde `503 IMPUESTO_COMISION_NO_CONFIGURADO` | Bloqueada por D-18 (solo el impuesto) |
| E7-06 #403 Autorización por monto | Implementado: 202, cola E0-08, `SOLICITUDES_PENDIENTES`, máximos duros | No consulta `GET /caja/solicitudes/{id}`: falta «esperando autorización» y el comprobante tras aprobar | `caja/aprobacion_monetaria.py`, `nucleo.py` | Frontend | Parcial |
| E7-07 #404 Comprobante | Completo | `BotonComprobante` | PR #682, `comprobantes.py` | — | Completa |
| E7-08 #405 Reverso | Integrado (PR #687 y `18ba30d0`), bandera apagada, 4 migraciones para SSMS | `ReversoTransaccion` | `transacciones/reversos.py`, `test_e708_*`, `test_trx03*` | El reverso de aportes depende de E7-10. Faltan el comprobante de reverso (front) y la certificación con las migraciones aplicadas | Parcial |
| E7-09 #53 Cuadre y cierre | Completo | Cuadre, devolución, cierres | PR #631, `test_e709_sql_local.py` | Aprobar el texto de #53 con `299005` | Completa |
| E7-10 #406 Aportes y redención | **No implementado.** E6-09 (#669) dejó `preparar_aporte`, `preparar_pago`, `confirmar_pago` y los tipos | Nada | `cuentas/aportes.py` sin consumidor; `preparar_paquete_contable.sql` define `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` (paquete AMPLIACION) | Código desbloqueado. Para operar hacen falta la aprobación E4-03 de las dos plantillas y la confirmación de la hoja 3103 | Pendiente |
| E7-11 #407 Transferencia interna | Completo | **Sin pantalla**: ni transferencia ni consulta de destino | PR #650 y #700, `caja/transferencias.py`, `test_e711_sql_local.py` | Frontend; asociaciones de comisión E1-12 | Parcial |
| E7-12 #408 Consulta y fin de día | Punto interbancario implementado en la rama local de E7-14 | `TransaccionesPage`, `FinDeDiaPage` | PR #602 y #686, `caja/fin_de_dia.py`, `test_e712_sql_local.py` | `INTERBANCARIAS_ENVIADAS` requiere integrar E7-14 y configurar el corte. Los índices `IX_Transaccion_Cuenta` e `IX_Transaccion_Jornada` requieren verificación en Dev por lectura | Completa (con dependencia) |
| E7-13 #63 Bóveda | Implementado (BOV-01 a BOV-04, traslado en dos pasos, asiento) | `features/boveda` | PR #338, #451, #496, #552 y #623 | El excedente mayor que el saldo responde `422 SALDO_INSUFICIENTE`; el criterio 3 pide `409 BOVEDA_SIN_EFECTIVO` | Parcial (contrato) |
| E7-14 #409 Interbancaria enviada | Infraestructura, órdenes, lotes, resultados y conciliación en rama local | Contrato OpenAPI | [Fase 3 y criterios](E7-interbancarias-fase3.md) | Certificar configuración contable I01–I03, cortes, auxiliares, catálogos, convenio, cargos y permisos efectivos | Pendiente de habilitación |
| E7-15 #410 Interbancarias recibidas | Recepción, aplicación I04/I05, resolución I06 y conciliación del tránsito en rama local | Contrato OpenAPI | [Fase 5, criterios y rendimiento](E7-interbancarias-fase5.md) | Pendientes auxiliar y plantillas I04–I06 ratificados, permisos efectivos y certificación del límite operativo | Pendiente de habilitación |
| E7-16 #411 Retención judicial | Nada | Nada | — | No existe la familia `CUENTAS_RETENCION_PAGO`. El pago interbancario depende de E7-14 | Bloqueada |
| E7-17 #64 Arqueo | **Corrección (12-12-2026): parcial.** BOV05 registra el conteo y aplica el ajuste en el mismo paso, sin testigo; BOV06 está obsoleta y solo termina arqueos históricos (409 si aprueba el arqueador; no revisa el testigo). No cumple los criterios 1 a 3 | `features/boveda` (sin testigo ni aprobación) | PR #552 | Backend: testigo, tercer aprobador y 403. Luego, el paquete ARQUEO | Parcial (backend) |
| E7-18 #65 Asientos automáticos | Dividida en E4-01, E3-05 y E4-03 | — | Comentario en #65 | — | No aplica |

## Plan priorizado (backend)

1. **E7-10 · Aporte en ventanilla.** `POST /caja/jornadas/{id}/aportes` sobre `AdaptadorVentanilla`. Consume `aportes.preparar_aporte` (tope bajo bloqueo y activación), la fila `TipoTransaccionCanal` VENT con `APORTE_CERTIFICADO` y el movimiento de caja de ingreso. Bandera apagada. Migración up/down con verificador para SSMS. Excepción acotada del bloqueo `CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO`, solo para el tipo de aporte.
2. **E7-10 · Pago de redención en efectivo.** `idRedencion` en el retiro, con `preparar_pago` y `confirmar_pago` y la plantilla `APORTE_REDENCION_CAJA`.
3. **E7-08 · Reverso del aporte**, con la transición de E6-09.
4. **E7-13 · Código de error del excedente de bóveda**, previo acuerdo con el responsable de Bóveda, porque cambia el contrato publicado.
5. **E7-14, E7-15 y E7-16:** solo cuando Contabilidad confirme las familias y las cuentas.

Frontend, una vez validado el backend: transferencia interna (E7-11), espera de autorización (E7-06), comprobante de reverso (E7-08), aporte y redención (E7-10), y verificación de los avisos de E7-03 y E7-04.
