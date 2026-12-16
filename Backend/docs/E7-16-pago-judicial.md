# E7-16 · Pago judicial interno

`POST /api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion` recibe `medio: Interna`, `idCuentaDestino` `referenciaJudicial`, `monto`, `idClienteBeneficiario` y `evidenciaSha256`. Devuelve 202 con el identificador de E0-08. La instrucción se congela y puede seguirse en las rutas de aprobación existentes. El alta de la solicitud carece de efectos sobre saldos, movimientos y asientos.

| Capacidad | Permiso candidato | Alcance |
| --- | --- | --- |
| Solicitar un pago judicial | `ret-ejecutar` | Rol candidato Cumplimiento y agencia de la retención |
| Aprobar el pago | `ret-ejecutar:aprobar` | Otra persona con permiso efectivo y alcance en la agencia |

Los permisos se reconocen en el backend sin concesiones por rol. Se requiere registrar la operación `RET-EJECUTAR` para el objetivo `Retencion` en SeguridadDB y confirmar los permisos efectivos en WorkOS. La instrucción requiere evidencia E5-08 del titular de origen, limpia, sin reemplazo y de clase ORDEN_PAGO_JUDICIAL. El SHA-256 identifica una instrucción de pago de un solo uso. El aprobador debe cotejar en el documento la autoridad, referencia, beneficiario, cuenta e importe. El servidor comprueba la titularidad del destino y vuelve a verificar la evidencia. El análisis antimalware no certifica la firma ni interpreta el texto.

Cada abono queda en Cuentas.PagoJudicial. Monto conserva lo inmovilizado inicialmente. MontoPagado acumula pagos. Se permite pagar hasta el remanente retenido. Si queda una parte de la orden sin cobertura, continúa activa y bloqueada aunque el remanente retenido llegue a cero. No se capturan depósitos posteriores automáticamente. El bloqueo solo se admite si el evento vigente es el vinculado al alta de esa orden. Los bloqueos históricos sin vínculo requieren revisión. No se desbloquea al pagar.

CooperativaDB confirma el descenso de saldo retenido, el débito, el crédito, el asiento AC-01, la transición a `Ejecutada` al cubrir la orden y el comprobante E0-08 en una transacción. La retención y las cuentas se revalidan bajo bloqueo. El comprobante y el vínculo único entre transacción y solicitud permiten recuperar la ejecución si se pierde la respuesta tras el commit.

El asiento debe corresponder al auxiliar restringido del asiento original y al capital del producto destino, ambos imputables y distintos. Contabilidad y Cumplimiento deben ratificar el tratamiento de cargos, retenciones parciales y casos excepcionales.

## Habilitación

| Paso | Qué | Quién | Cómo |
| --- | --- | --- | --- |
| 1 | Operación `RET-EJECUTAR` y evento `CTA_RETENCION_EJECUTADA` | Desarrollo | `migrations/seguridad/202612161600_e716_pago_judicial` |
| 2 | Tipo `Ejecucion_Retencion`, tipo de asiento y concepto `CUENTAS_RETENCION_PAGO` | Desarrollo | `migrations/cooperativa/202612161600_e716_pago_judicial` (requiere 202612082000) |
| 3 | Plantilla `CUENTAS_RETENCION_PAGO`: DEBITO `PRODUCTO`/`RESTRINGIDO` y CREDITO `CONTRAPRODUCTO`/`CAPITAL`, ambas sobre `PRINCIPAL` y sin cuenta fija | Contabilidad | API de plantillas (E4-03), con aprobación de otra persona |
| 4 | Código de procesamiento SIS (6 dígitos) y prefijo de comprobante exclusivo (3 letras) | Transacciones | Decisión institucional |
| 5 | Fila SIS con `Permitido=0` | Operaciones | `scripts/sql/e7/configurar_e716_pago_judicial.sql` con `e716_accion='CONFIGURAR'` |
| 6 | Permisos `ret-ejecutar` (Cumplimiento) y `ret-ejecutar:aprobar` (otra persona) | Seguridad | WorkOS |
| 7 | Clases documentales judiciales | Operaciones | Certificar E5-08 y ejecutar `scripts/sql/e7/habilitar_e716_clases_documentales.sql` en CooperativaDB. |
| 8 | Fila SIS en `Permitido=1` | Operaciones | El mismo script de SIS con `e716_accion='HABILITAR'` y `e716_certificacion_operativa='CONFIRMADA'`, después de verificar ambas clases, la plantilla vigente y los controles operativos. |

El catálogo de clases activas se consulta por `GET /api/v1/clientes/{idCliente}/archivos/clases`. El script activa exclusivamente las dos filas sembradas por #790 y exige que permanezcan opcionales para altas de clientes. Operaciones comprueba `Estado='A'` para ambas con el verificador y confirma que E5-08 almacena, analiza y recupera evidencia con los permisos previstos.

Para verificar WorkOS, iniciar sesiones separadas en la organización destino y revisar `/api/v1/auth/me` y las agencias efectivas. La persona que solicita tiene `CUMPLIMIENTO` y `ret-ejecutar`. Para la pantalla de retenciones necesita `cta-retencion` y, para seleccionar y leer la evidencia, `cli-archivo-ver`. Cargar evidencia usa `cli-archivo`. La otra persona tiene `ret-ejecutar:aprobar` con alcance sobre la agencia. Para retención y levantamiento, revisar `cta-retencion` y los roles del catálogo. Una prueba en una instancia QA con evidencia y fondos de ensayo debe mostrar `puedeAprobar=false` para el solicitante y `true` para el aprobador elegible. Comprobar 403 para autoaprobación y para un tercero sin permiso, y verificar la evidencia documental del beneficiario y del levantamiento. Los catálogos SQL comprueban la operación registrada. Las sesiones prueban el permiso efectivo.

En SSMS, confirmar el servidor de backend-dev2 y `DB_NAME() = 'CooperativaDB'`. Usar la misma conexión para el contexto y para cada script. Sustituir los dos `NULL` por los valores ratificados antes de ejecutar `CONFIGURAR`.

```sql
IF DB_NAME() <> N'CooperativaDB' THROW 57716, N'Base incorrecta.', 1;
DECLARE @procesamiento varchar(32) = NULL, @prefijo varchar(32) = NULL;
IF @procesamiento IS NULL OR @prefijo IS NULL
    THROW 57716, N'Faltan código y prefijo ratificados.', 1;
EXEC sys.sp_set_session_context N'migration_database', N'CooperativaDB';
EXEC sys.sp_set_session_context N'e716_procesamiento', @procesamiento;
EXEC sys.sp_set_session_context N'e716_prefijo', @prefijo;
EXEC sys.sp_set_session_context N'e716_accion', N'CONFIGURAR';
EXEC sys.sp_set_session_context N'e716_certificacion_operativa', NULL;
```

Ejecutar `configurar_e716_pago_judicial.sql` y comprobar `Permitido=0`. Tras certificar E5-08, ejecutar `habilitar_e716_clases_documentales.sql` en CooperativaDB. Solo en la ventana de activación, con ambas clases, el auxiliar restringido histórico, el capital destino, la plantilla vigente y los permisos certificados, cambiar el contexto a `e716_accion='HABILITAR'` y `e716_certificacion_operativa='CONFIRMADA'` y volver a ejecutar `configurar_e716_pago_judicial.sql` con el mismo código y prefijo. Verificar en ambas bases y cerrar la sesión de SSMS.

Verificadores de solo lectura: `scripts/sql/e7/verificar_e716_pago_judicial_cooperativa.sql` y `verificar_e716_pago_judicial_seguridad.sql`. Con evidencia válida y antes del paso 7 la API responde 503 `CONFIGURACION_INCOMPLETA` o `PAGO_JUDICIAL_NO_CONFIGURADO`, sin efectos. Volver a `Permitido=0` también bloquea los reversos de la operación. Las pruebas SQL (`E716_SQL_LOCAL=1`) aplican las migraciones y el script sobre copias desechables con un código (`902016`), un prefijo (`QJD`) y una plantilla sintéticos.

## Publicación (apagada)

La rama se publica con la funcionalidad apagada: sin la fila SIS en `Permitido=1` y sin la plantilla aprobada, la solicitud y la ejecución responden 503 sin efectos. `ret-ejecutar` y `ret-ejecutar:aprobar` no se conceden a ningún rol en `permisos.py`.

Orden exacto de despliegue:

1. Verificar en SSMS que existen las migraciones previas: E6-05 (`202611241400_cuentas_retenciones`, `202611251400_cuentas_origen_retenciones`, `202611271100_auditoria_retencion`) y `202612082000_contabilidad_tipos_asiento_modulo` en CooperativaDB.
2. SeguridadDB: `migrations/seguridad/202612161600_e716_pago_judicial.up.sql`.
3. CooperativaDB: `migrations/cooperativa/202612161600_e716_pago_judicial.up.sql`.
4. Aplicar E5-08 y 202612171000_e605_remanente antes de 202612171100_e716_pagos en CooperativaDB. Resolver las solicitudes del contrato anterior antes de actualizar. Desplegar el backend. La clase documental queda inactiva hasta habilitación institucional. Mantener los controles existentes de canal, plantilla y permisos.
5. Ejecutar los verificadores de solo lectura de ambas bases.
6. Pasos 3 a 8 de la tabla de habilitación, en ese orden, solo cuando las decisiones institucionales estén tomadas.

Reversión: los `.down.sql` en orden inverso (CooperativaDB, luego SeguridadDB), solo si no hay solicitudes ni transacciones `Ejecucion_Retencion`.

### Contrato para frontend

`POST /api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion` (`CTASolicitarEjecucionRetencion`).

Cuerpo `PagoJudicialInterno`: `medio` (solo `"Interna"`), `idCuentaDestino` (entero positivo) y `referenciaJudicial` (1 a 60 caracteres), `monto` positivo con hasta dos decimales, `idClienteBeneficiario` entero positivo y `evidenciaSha256` de 64 caracteres hexadecimales en minúsculas. Los errores BENEFICIARIO_INVALIDO y EVIDENCIA_INVALIDA devuelven 409.

Respuesta 202 `SolicitudAceptada`. El seguimiento y la aprobación usan las rutas E0-08 existentes (`/aprobaciones`).

Errores que la pantalla debe mostrar por `codigo`:

| Código | HTTP |
| --- | --- |
| `PAGO_JUDICIAL_NO_CONFIGURADO`, `CONFIGURACION_INCOMPLETA`, `OPERACION_NO_CONFIGURADA` | 503 |
| `MISMA_CUENTA`, `RETENCION_NO_JUDICIAL`, `REFERENCIA_JUDICIAL_INVALIDA` | 422 |
| `RETENCION_NO_VIGENTE`, `RETENCION_REQUIERE_REVISION`, `DIA_CERRADO`, `SOLICITUD_DESACTUALIZADA` | 409 |
| `RETENCION_NO_ENCONTRADA` | 404 |
| `AGENCIA_REQUERIDA` | 403 |

La acción solo debe mostrarse a quien tenga `ret-ejecutar` (`/auth/me`).

El contrato admite exclusivamente pagos internos. El siguiente anexo histórico queda fuera de alcance y no es una instrucción de implementación.
## Anexo histórico excluido del contrato

El issue #411 incluye el destino interbancario en la descripción y el trabajo de backend. El primer criterio de aceptación prueba solo el destino interno. El contrato vigente admite exclusivamente `Interna`. Una petición interbancaria se rechaza en la validación, antes de E0-08 y sin efectos financieros. La revisión no cambia ninguna migración interbancaria aplicada.

La propuesta que debe ratificar Contabilidad es restituir el principal a la misma retención en caso de cancelación o rechazo, sin aumentar el disponible de la cuenta. La retención quedaría `Ejecutada` al confirmar la liquidación. La devolución posterior a una liquidación confirmada necesita una instrucción aparte. E7-14 ya considera la orden confirmada terminal y no utiliza su reintegro I03 para ese caso.

| Momento | Diseño técnico verificable |
| --- | --- |
| Solicitud y aprobación judicial | E0-08 congela retención, principal, origen, institución, beneficiario, cuenta destino y referencia. La autoaprobación permanece prohibida. La decisión judicial no sustituye el control monetario aplicable ni la aprobación de envío de E7-14. |
| Fondeo | Crear una entrada de fondeo única por retención y solicitud en CooperativaDB. En el mismo commit, bloquear la retención y la cuenta, reducir `Saldo` y `SaldoRetenido` por el mismo principal, registrar el movimiento de débito, el asiento de fondeo, la orden Creada y el trabajo durable que publicará su aprobación. Registrar la retención como en liquidación y excluirla de liberación, vencimiento y otros pagos. El disponible conserva su valor. |
| Reutilización E7-14 | Extraer un punto de entrada para una orden ya fondeada. Conserva catálogo, beneficiario, alcance, I02, lotes, estados, auditoría y cola interbancaria. El alta ordinaria de E7-14 valida y debita una cuenta. Invocarla después del fondeo judicial produciría un segundo débito y queda fuera del diseño. La fila de fondeo aporta transacción, asiento, huella y orden ya vinculados. |
| Rechazo o cancelación previa a liquidar | Bloquear orden y retención en orden estable. Reutilizar el trabajo de compensación E7-14, con tratamiento judicial explícito. Registrar en la misma transacción el crédito, la reposición de `SaldoRetenido`, la reactivación de la misma retención y el asiento compensatorio. Confirmar el estado terminal de la orden después de esos efectos. La restricción única por orden y etapa evita una segunda reposición. |
| Confirmación | El asiento I02 y la actualización a `Ejecutada` de la retención se confirman junto con la liquidación y el historial. Confirmación y reintegro compiten por el mismo bloqueo. |
| Reintegro temporalmente imposible | Mantener la obligación durable con su orden, huella, importe y causa. Si hay cierre contable, resolver una fecha permitida al reintentar. Si la cuenta está cerrada o el destino contable disponible perdió vigencia, conservar el pendiente para resolución controlada. No dar por reintegrado ni liberar disponibilidad. |
| Devolución después de confirmar | Registrar una obligación de devolución con referencia externa y clave única. La propuesta todavía no define la contrapartida ni el efecto sobre la retención ejecutada. El abono queda bloqueado hasta una resolución ratificada. |
| Recuperación entre bases | Confirmar fondeo, asiento, orden, evidencia y trabajo en una sola base. Publicar la solicitud por correlación durable con E0-08 y recuperar su ID ante pérdida de respuesta. Cada efecto usa clave de etapa y huella guardada. La configuración incompleta bloquea exposiciones nuevas. Una obligación ya creada conserva los datos autorizados para que un trabajador o un operador pueda recuperarla. |

### Familias contables por ratificar

- Fondeo judicial interbancario. Traslado del auxiliar restringido acreditado al constituir la retención hacia el auxiliar de órdenes por liquidar. Determinar si `CUENTAS_RETENCION_PAGO` admite una variante interbancaria o si se requiere una familia específica. El asiento se genera una vez y sustituye el I01 ordinario del cliente.
- Restitución judicial previa a liquidación. Espejo del fondeo hacia el mismo auxiliar restringido respaldado por el asiento original. El I03 ordinario de E7-14 devuelve al capital de la cuenta y requiere una variante judicial. El movimiento aumenta tanto el saldo como el retenido.
- Liquidación. Reutilización de I02 sujeta a la confirmación de que opera sobre el mismo auxiliar de órdenes por liquidar del fondeo.
- Devolución posterior a la liquidación. Definir familia, contrapartida, enlace con la referencia externa y efecto sobre la orden y la retención. Ningún catálogo o plan de cuentas de producción fue modificado.

### Pruebas de la futura integración

Verificar fondeo concurrente y reintentos con una sola transacción, un solo asiento y una sola orden. Pérdida de respuesta de SeguridadDB y recuperación por correlación. Rechazo y cancelación intercalados con confirmación. Restitución con disponible constante. Rechazo cuando ya existe liquidación. Periodo cerrado, cuenta cerrada y configuración incompleta. Recuperación tras reinicio con banderas apagadas. Y trazabilidad contable con un auxiliar sintético por cada familia. Las pruebas actuales cubren el pago interno atómico, la aprobación independiente, la idempotencia y la recuperación. La reposición judicial de una orden interbancaria permanece pendiente de implementación y pruebas después de la decisión institucional.
