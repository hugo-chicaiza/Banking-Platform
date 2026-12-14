# E7-15 · Resolución y conciliación de tránsito

La fase 5 de [E7-15 #410](https://github.com/hugo-chicaiza/Banking-Platform/issues/410) continúa la [recepción de fase 4](E7-interbancarias-fase4.md). Toda la validación se ejecutó en SQL Server local con datos sintéticos.

## Contratos y autorización

- `GET /interbancarias/recibidas?estado=EnTransito` lista la agencia operativa paginada por `desdeId`. Se admiten los demás estados del contrato.
- `POST /interbancarias/recibidas/{idRecibida}/asignacion` prepara el destino por ID de cuenta.
- `POST /interbancarias/recibidas/{idRecibida}/devolucion` exige motivo imprimible y referencia de devolución de la simulación.
- Ambas preparaciones requieren `Idempotency-Key` y devuelven 202. Repetir con la misma identidad, clave y datos recupera la resolución original.
- `GET /interbancarias/recibidas/resoluciones/{idResolucion}` distingue estado financiero de la resolución, estado técnico del trabajo, decisión E0-08 y código de error. El detalle de la obligación y de la preparación conserva las referencias y el motivo en el expediente. [OpenAPI](../contract/interbancarias.json).

Preparación y consulta reutilizan `tib-recibidas-preparar`. Quien tiene `tib-recibidas:aprobar` puede consultar y decidir en E0-08 dentro de su agencia asignada. El catálogo E0-08 usa los roles candidatos de fase 4, `CONTADOR` y `SUPERVISOR`, para la preparación. Backend vuelve a exigir capacidades efectivas y alcance de agencia. E0-08 prohíbe la autoaprobación por sujeto e identidad interna. WorkOS y las concesiones efectivas siguen pendientes de certificación.

## Efecto y consistencia

La preparación verifica que exista el asiento de ingreso I05 y valida destino, configuración y plantillas. Registra una intención durable y un trabajo de publicación en CooperativaDB. Conserva la huella de los datos, la versión de la obligación, el auxiliar y movimiento originales y la configuración autorizable. La preparación deja la transferencia `EnTransito` y su saldo intacto.

Una resolución activa por transferencia se respalda con bloqueo de la recibida e índice único filtrado. Una única operación E0-08, `TIB-RESOLUCION`, coordina las dos alternativas y registra al aprobador. El comprobante E0-08 y el efecto interbancario tienen controles de unicidad independientes:

| Decisión | Contabilización y estado |
| --- | --- |
| Asignar | E7-01 acredita CAPITAL de una cuenta elegible. AC-01 I06A consume exactamente el movimiento original del auxiliar. Tras confirmar los dos efectos la transferencia queda `Asignada`. |
| Devolver | AC-01 I06D consume el movimiento original del auxiliar por la plantilla ratificada. La referencia del expediente identifica la devolución simulada. Tras confirmar el asiento la transferencia queda `Devuelta`. |

El día contable y el período se evalúan al ejecutar. Una cuenta cerrada invalida la asignación sin crédito. Una denegación, cancelación confirmada o falla definitiva de elegibilidad libera la propuesta para que se prepare otra. Un cierre contable o un problema recuperable conserva la aprobación. La pérdida de respuesta después del commit de SeguridadDB se reconcilia por correlación. Si ocurre después del commit de CooperativaDB, el comprobante permite cerrar E0-08 sin reaplicar. Los trabajos inciertos o agotados quedan visibles para revisión. La devolución produce un asiento en la simulación interbancaria.

## Conciliación nocturna del tránsito

`TIB_CONCILIACION_TRANSITO` corre cada quince minutos y toma cortes de días contables cerrados anteriores al día vigente. Reconstruye las obligaciones abiertas con los efectos I05 hasta el mismo día contable y resta únicamente I06A/I06D del mismo corte. Valida, por efecto, el asiento, la agencia, la fecha, el saldo en el auxiliar, el estado de negocio, la resolución y el vínculo esperado a una transacción cuando corresponde.

`InterbancariaTransitoAuxiliar` requiere cuenta imputable, lado del movimiento de ingreso, vigencia y referencia de ratificación por organización y agencia. El saldo se compara con todos los movimientos contabilizados del auxiliar al cierre. Un movimiento de otra procedencia o sin agencia impide certificar incluso si el saldo neto coincide. El resultado y la evidencia de diferencia quedan inmutables. El verificador muestra corte, estado de revisión, transferencias, referencias y asientos implicados. El proceso solo registra evidencia.

El código **11050505** de #410 no existe en el catálogo SQL local consultado. Por tanto, el ensayo no determina su uso institucional ni si comparte movimientos en el ambiente real. Para certificar se requiere ratificar un auxiliar exclusivo por agencia y contrastar la totalidad de sus movimientos históricos. Si la institución usa un auxiliar compartido, hace falta una dimensión contable fiable que identifique y aísle los ingresos y resoluciones interbancarias. El proceso actual clasifica un caso compartido o sin ratificación como `NoCertificable`.

## Rendimiento de fase 4

El [ensayo de rendimiento local](../tests/integration/test_e715_rendimiento_sql_local.py) genera créditos I04 de una sola agencia y una misma cuenta. Instrumenta recepción, publicación, aprobación, validación de cuenta, resolución de CAPITAL, validación de plantilla, núcleo de crédito, AC-01 y los procedimientos de contabilización. Captura ejecuciones SQL sin parámetros con los eventos de SQLAlchemy. A partir del primer crédito lanza una segunda petición `UPDLOCK` sobre la cuenta y muestrea las esperas SQL Server. Los tiempos de etapas anidadas son inclusivos y los conteos SQL por etapa son exclusivos. El contador de ejecuciones en lote se solapa con las etapas y se reporta aparte.

| Líneas | Preparación | Publicación | Aprobación y aplicación | Espera de la cuenta | AC-01 | Contabilización SQL | Ejecuciones SQL del flujo | Muestras `LCK_M_U` |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0,524 s | 0,358 s | 10,421 s | 9,210 s | 4,839 s | 0,663 s | 2.678 | 18 |
| 500 | 0,930 s | 0,139 s | 44,848 s | 44,639 s | 20,238 s | 2,413 s | 13.078 | 88 |
| 1.000 | 3,011 s | 0,176 s | 102,511 s | 102,310 s | 45,723 s | 5,160 s | 26.087 | 200 |
| 5.000 | 11,979 s | 0,243 s | 586,853 s | 586,449 s | 255,646 s | 22,144 s | 130.091 | 1.147 |

El escenario de 5.000 líneas tomó 8,143 s más que la prueba de fase 4 de 578,71 s. La segunda corrida incluye instrumentación y una petición concurrente, por lo que la diferencia no estima por sí sola el costo de concurrencia. El núcleo de crédito consumió 530,482 s, incluidos los 255,646 s de AC-01. Los procedimientos de contabilización consumieron en promedio 4,43 ms por línea, y AC-01 en conjunto 51,13 ms por línea. La petición concurrente sobre la misma cuenta permaneció bloqueada casi toda la aplicación.

El catálogo del laboratorio tiene `UQ_Cuenta_Numero` y `PK_Cuenta` para localizar las cuentas, `UX_AsientoContable_Evento` para la clave idempotente y los índices de movimientos por cuenta, agencia y asiento. El lote repite consultas por línea aun cuando las 5.000 comparten cuenta y subproducto. Por crédito se observaron 26 ejecuciones SQL en las etapas internas. Once corresponden a llamadas de AC-01 fuera de sus dos procedimientos de contabilización, seis al núcleo de crédito, cuatro a la resolución de CAPITAL y tres a la validación previa de plantilla. El tiempo de los dos procedimientos es solo una fracción del tiempo acumulado de AC-01. El recorrido de cuenta por número usa grupos, pero el control posterior de operabilidad consulta una vez por cuenta distinta. La prueba de una sola cuenta no mide ese costo con una cartera dispersa.

Opciones para revisión, todas con un único commit y asiento por línea:

1. **Reusar datos estables durante el lote.** Resolver y bloquear una vez las reglas de CAPITAL por subproducto y fecha, y reusar la plantilla versionada. CAP y plantilla representan siete ejecuciones por crédito y deben mantenerse consistentes durante la transacción. Medir tras el cambio y mantener las verificaciones AC-01 de cada asiento.
2. **Reducir viajes a SQL.** Evaluar entradas por conjunto y una llamada contable por grupo de líneas, conservando numeración, trazabilidad, unicidad y los invariantes de E7-01 y AC-01. La evidencia no justifica agregar índices genéricos. Para conciliación a gran escala, validar con planes reales si conviene un índice compuesto de movimientos por cuenta, agencia y asiento.
3. **Límite operativo y ventana.** Usar **100 líneas como tope piloto** durante una ventana supervisada mientras se optimiza. Incluso a ese volumen la espera medida se acerca al tiempo de adquisición de 10 s del bloqueo de contabilización de AC-01. Para actividad concurrente de ventanilla hace falta probar un tamaño menor bajo carga representativa. Cambiar el límite de operación corresponde a E0-09 y requiere decisión institucional. La fase mantiene los máximos técnicos y la aplicación atómica.

## Migraciones y criterios

1. Con las fases 1–4 instaladas, aplicar **CooperativaDB** `202612121590_interbancarias_transito.up.sql`.
2. Aplicar **SeguridadDB** `202612121600_interbancarias_resolucion.up.sql`.
3. Ejecutar verificadores de solo lectura en [CooperativaDB](../scripts/sql/verificacion/e7_interbancarias_cooperativa.sql) y [SeguridadDB](../scripts/sql/verificacion/e7_interbancarias_seguridad.sql).
4. El retiro en una instalación vacía sigue el orden inverso. Los `down` protegen ratificación, resoluciones, evidencia de conciliación y solicitudes o ejecuciones con historial.

| Criterio | Evidencia |
| --- | --- |
| M7 AC 35 | Ingreso I04/I05 de fase 4 y resolución I06A/I06D de fase 5. |
| M7 AC 36 y 37 | Unicidad, idempotencia y límites del archivo de fase 4. |
| AC4 | Comparación nocturna y persistencia de diferencias al mismo corte. Validado con auxiliar exclusivo y con un movimiento ajeno en el laboratorio. |

La entrega habilita la revisión técnica. El convenio, las cuentas y plantillas I04–I06, el aislamiento del auxiliar, los permisos efectivos y la ventana operativa siguen pendientes de certificación institucional.
