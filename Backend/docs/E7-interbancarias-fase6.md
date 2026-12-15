# E7-14 y E7-15 · Auditoría integral de backend

Base revisada `origin/develop` `a6d744b3`. La auditoría cubre [#409, salida](https://github.com/hugo-chicaiza/Banking-Platform/issues/409), [#410, recepción](https://github.com/hugo-chicaiza/Banking-Platform/issues/410) y los puntos interbancarios de E7-12. La evidencia financiera usa SQL Server local y cuentas sintéticas.

## Criterios y evidencia

| Historia | Criterio | Evidencia y estado |
| --- | --- | --- |
| E7-14 | M7 AC 31 · Débito y orden creada | Validado localmente con E7-01 y AC-01 I01. El límite duro rechaza sin solicitud. Sobre umbral se congela la intención y se difiere el débito. La ejecución revalida cuenta, saldo, límites, fecha y alcance. La prueba usó cuentas sintéticas. Queda pendiente I01 institucional. |
| E7-14 | M7 AC 32 · Autoaprobación | Validado. E0-08 verifica sujeto e ID interno y separa la aprobación monetaria de la aprobación de la orden. |
| E7-14 | M7 AC 33 · Lote y hash | Validado. Una agencia, corte E0-09, vínculos únicos, SHA-256 de los bytes descargados y evidencia de descarga. |
| E7-14 | M7 AC 34 · Confirmación o rechazo | Validado para principal y tarifa cero. I02 o I03 por AC-01, cierre financiero único, cancelación por el creador y compensación recuperable. Pendiente política de cargos y asientos institucionales. |
| E7-14 | M7 AC 40 · CSV | Validado. Fórmulas, espacios y controles iniciales, delimitación y bytes inmutables del formato `TIB-SIM-1`. |
| E7-14 | Conciliación nocturna | Validada con auxiliar de laboratorio y mismo corte. Se reconstruyen órdenes abiertas a partir de I01/I02/I03 y E7-12 distingue saldo, diferencia y certificación. Falta la ratificación del auxiliar institucional. |
| E7-15 | M7 AC 35 · Acreditación y tránsito | Validado con I04/I05. Cuenta bloqueada elegible recibe el abono, cerradas y anuladas quedan en tránsito. I06A/I06D compiten por una sola resolución, con E0-08, y la devolución es contable simulada. |
| E7-15 | M7 AC 36 · Duplicados | Validado con índice de referencia activa, unicidad de archivo, reintentos por clave y carreras. Una referencia repetida se informa por línea. |
| E7-15 | M7 AC 37 · Tipo y límite | Validado con formato `TIB-REC-SIM-1`, extensión, MIME, UTF-8 y límites declarados y efectivos. La lectura termina al superar el límite aunque falte longitud declarada. |
| E7-15 | AC4 · Conciliación de tránsito | Validado al mismo día contable con I05/I06 y movimientos de todo el auxiliar. Un asiento ajeno produce `NoCertificable` incluso si el neto coincide. El histórico identifica referencias, asientos y estado de revisión. Falta certificar el auxiliar institucional. |

Los efectos de dinero y evidencia de ejecución se fijan en la transacción de CooperativaDB. La base destino impone una sola etapa financiera por orden o transferencia. E0-08 recupera la confirmación entre bases por correlación y comprobante. Si fallan las validaciones o el asiento, el lote conserva su estado anterior. Las obligaciones de recepción, reintegro y resolución pueden recuperarse con banderas apagadas. La fase 6 también permite enviar desde el corte una orden ya aprobada y debitada con la bandera de admisión apagada. Una intención monetaria aún sin débito sigue sujeta a la admisión vigente.

En I01 e I03, antes de confirmar el estado, se compara la firma del asiento efectivamente registrado con la firma exigida por la compensación. I06A también comprueba el abono real a CAPITAL además de la salida del auxiliar. La prueba del lote entrante simula un asiento inconsistente después del movimiento de cuenta y verifica rollback y recuperación. El contrato de #409 expone resultado saliente en una sola ruta, `/resultado`, con variantes tipadas para confirmación y rechazo.

## Hallazgos

| Severidad | Hallazgo y disposición |
| --- | --- |
| Alta · bloqueo operativo | Una recepción de 5.000 líneas puede retener durante minutos los recursos de cuenta y contabilización. La optimización conserva la atomicidad. El límite piloto propuesto queda en 100 líneas, solo en ventana supervisada y mediante E0-09. |
| Alta · habilitación financiera | Tres auxiliares candidatos ausentes del catálogo local. Las cuentas, plantillas y contrapartidas reales quedan pendientes de aprobación y pruebas representativas. Un cierre sin ese respaldo carece de certificación. |
| Alta · corregido en backend | La bandera saliente podía detener el envío de una obligación ya debitada y aprobada. El envío y los efectos de cierre mantienen permiso, alcance, corte y validación financiera, con la bandera aplicada al ingreso de nuevas exposiciones. |
| Alta · corregido en E7-12 | Cumplir el envío del corte no demuestra conciliación. La respuesta conserva el punto operativo y añade puntos separados para las conciliaciones de salida y tránsito. Un auxiliar compartido o inválido bloquea la certificación. La consulta verifica ambas condiciones antes de presentar un corte cuadrado y conserva la evidencia histórica. |
| Media · pendiente institucional | Tratamiento de comisión, impuestos y reintegro a una cuenta cerrada. Las altas se restringen a tarifa cero. La recuperación del principal conserva evidencia y el saldo queda pendiente hasta que una compensación válida se confirma. |
| Media · evidencia externa pendiente | Permisos efectivos de WorkOS, retención institucional del archivo y disponibilidad del lote bajo carga representativa. No se encontró `SECURITY_GUIDELINES.md` en la rama ni en el árbol revisado de develop. La auditoría se apoya en el código, pruebas y requisitos seleccionados de ASVS. |
| Baja · documentado | El `down` que retira banderas se ejecuta al final bajo un contexto verificado. El orden inverso estricto es rechazado deliberadamente. |

## Seguridad y permisos

Se verificaron autorización por ruta y por recurso, acceso por organización y agencia, autor distinto de aprobador, motivos y huellas inmutables, límites del archivo y protección de CSV. Los flujos E0-08 conservan huellas, códigos e identificadores técnicos. El CSV saliente contiene los campos confidenciales necesarios, por lo que descarga requiere capacidad expresa, agencia y auditoría. El multipart entra por un solo campo con límite de bytes real. La respuesta de error se limita a código y posición sin repetir datos personales. El fin de día expone cantidades, importes y diferencias dentro del alcance E7-12. Referencias de verificación [OWASP ASVS 5.0](https://asvs.owasp.org/), [V8 Autorización](https://github.com/OWASP/ASVS/blob/master/5.0/en/0x17-V8-Authorization.md), [V5 Archivos](https://github.com/OWASP/ASVS/blob/master/5.0/en/0x14-V5-File-Handling.md) y [V2 Lógica de negocio](https://github.com/OWASP/ASVS/blob/master/5.0/en/0x11-V2-Validation-and-Business-Logic.md).

| Slug candidato | Alcance protegido | Separación y roles candidatos |
| --- | --- | --- |
| `tib-orden-crear` | Alta, consulta propia y cancelación propia en Creada | Asesor/Cajero asignado. |
| `tib-monetaria:aprobar` | Decidir intención monetaria por E0-08 | Supervisor designado, distinto del solicitante. |
| `tib-orden:aprobar` | Decidir orden debitada por E0-08 y consulta de la agencia | Aprobador interbancario designado, distinto del creador. |
| `tib-lote-operar` | Generar y descargar lote, consultar motivos y registrar resultado | Operador designado con agencia asignada. |
| `tib-recibidas-preparar` | Cargar archivo/registro individual, preparar asignación o devolución y consultar | Contador o Supervisor designado. |
| `tib-recibidas:aprobar` | Decidir lote y resolución en E0-08 y consultar | Aprobador independiente designado. |

La matriz consolida las capacidades exigidas por backend. La institución debe acreditar roles y permisos efectivos en WorkOS y asignaciones de agencia en SeguridadDB. ADMIN por sí solo no reemplaza la capacidad.

## Optimización y perfil

La recepción resuelve CAPITAL una vez por subproducto de la transacción y carga catálogo de canal y país una vez. La precarga usa lecturas serializables acotadas y restablece el aislamiento de sesión antes de las escrituras. Los bloqueos de las lecturas protegidas se mantienen hasta el commit, también frente a cambios concurrentes de configuración. La prueba local verifica esa retención. [SQL Server, niveles de aislamiento](https://learn.microsoft.com/en-us/sql/t-sql/statements/set-transaction-isolation-level-transact-sql?view=sql-server-ver17).

AC-01 sigue resolviendo y validando la plantilla vigente por asiento. Se eliminó la segunda resolución preliminar idéntica en I04. En su lugar, el cierre por conjunto verifica en SQL que cada asiento persistido abona el principal en CAPITAL, y actualiza el estado, efectos e historial en el mismo commit. Si una sola línea no verifica, se revierte toda la aplicación. La numeración conserva su bloqueo transaccional y se toma una sola vez para el lote. El motor de AC-01, su idempotencia y sus consumidores conservan su interfaz.

En el catálogo local, el plan estimado de cuenta usa `UQ_Cuenta_Numero` más el acceso a `PK_Cuenta` para agencia y subproducto. El plan estimado para importe contabilizado usa `IX_MovimientosContables_Asiento` más la búsqueda por PK. Estos planes no justifican agregar índices en la fase 6. Para auxiliares de gran volumen, estudiar planes reales con una base representativa y considerar el costo de escritura de un índice compuesto.

Un AC-01 por conjunto exigiría un contrato de lote para claves idempotentes, importes, distribución e identificadores de asiento; tendría que validar cada plan con la misma lógica y retener auditoría y numeración por línea. Antes de modificar ese motor se requiere revisar impacto en ventanilla, bóveda, créditos y cierres, y demostrar paridad contable, concurrencia, mezcla de fechas y rollback. La optimización local actual no ejecuta ese diseño.

| Créditos | Aplicación fase 5 | Aplicación fase 6 | Espera concurrente fase 5 → 6 | Ejecuciones SQL fase 5 → 6 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 10,421 s | 7,885 s | 9,210 → 6,850 s | 2.678 → 1.686 |
| 500 | 44,848 s | 36,895 s | 44,639 → 36,769 s | 13.078 → 8.086 |
| 1.000 | 102,511 s | 77,500 s | 102,310 → 77,316 s | 26.087 → 16.095 |
| 5.000 | 586,853 s | 557,710 s | 586,449 → 557,346 s | 130.091 → 80.099 |

A 5.000 líneas se redujeron **38,43 %** las ejecuciones SQL y **4,97 %** el tiempo de aplicación frente al perfil de fase 5. La prueba sin perfil de fase 4 registró 578,71 s. AC-01 conservó las 5.000 llamadas y los 5.000 asientos, y consumió 265,473 s, de los cuales 23,529 s correspondieron a los procedimientos de contabilización. Las lecturas de CAPITAL bajaron de 5.000 a una llamada con cuatro ejecuciones SQL en la prueba de un subproducto. Se observaron 1.087 muestras de espera `LCK_M_U` frente a 1.147. La última muestra de volumen coincidió con otras validaciones del laboratorio. La comparación es orientativa sobre capacidad y no certifica latencia institucional.

`TIB_ARCHIVO_MAX_LINEAS` conserva 5.000 como valor inicial y capacidad técnica. El máximo piloto de 100 es una propuesta de valor por agencia en E0-09. La fase 6 no lo asigna ni lo codifica como límite de negocio. Para operar con concurrencia habitual hacen falta mediciones representativas y certificación de una ventana.

## Despliegue técnico y habilitación funcional

**Despliegue técnico.** Deben estar instaladas las dependencias del paquete, verificarse los hashes y ejecutar las once migraciones contra sus bases en el orden indicado. En actualización, preservar las tablas existentes, las huellas y la historia, y no intentar un retiro destructivo con operaciones. [Paquete SSMS y hashes](../scripts/sql/e7/interbancarias_ssms/LEEME.md).

**Habilitación funcional.** Contabilidad y Tesorería deben ratificar I01–I06A/I06D, cuentas y contrapartidas, exclusividad y saldo inicial del auxiliar, reintegros a cuentas cerradas, política de comisión, impuesto y devolución. `23020505`, `11030505` y `11050505` no aparecen en el catálogo del laboratorio consultado. El formato es simulado y versionado. Quedan por acordar el catálogo de instituciones, motivos de rechazo, canal y tipos, límites y horarios de corte, retención y permiso de descarga, ventana y permiso efectivo de cada rol. Activar banderas requiere esa certificación.

## Verificación local

| Comprobación | Resultado |
| --- | --- |
| Suite estándar | 8.534 aprobadas, 917 omitidas, 84,19 % de cobertura |
| Suite con SQL local habilitado | 8.669 aprobadas, 781 omitidas, 85,12 % de cobertura. El caso dedicado de volumen máximo se ejecutó por separado |
| Pruebas dirigidas | 45 unitarias y 5 de SQL local aprobadas, con pruebas de configuración concurrente, contabilización y fin de día |
| Perfil SQL local | 4 volúmenes aprobados, incluidos 5.000 asientos en un commit |
| Prueba dedicada de volumen máximo | Aprobada. 5.000 líneas acreditadas, saldo verificado y 5.000 efectos I04. Preparación 3,93 s. Aprobación y aplicación 454,50 s en una prueba sin la instrumentación ni el competidor del perfil |
| Ruff, Pyright y Bandit | Sin errores ni hallazgos |
| Contratos | OpenAPI interbancario coincide con el contrato versionado. E7-12 preserva sus esquemas y agrega códigos de punto |
| Migraciones | 22 hashes verificados. Aplicación de las 11 migraciones dos veces, verificadores y rollback protegido en bases de laboratorio |

## Archivos por componente

| Componente | Ubicación |
| --- | --- |
| Órdenes, recepción, tránsito, recuperación y conciliación | `Backend/app/modules/interbancarias` |
| Registro E0-08, programación de recuperadores y cierre diario | `Backend/app/modules/aprobaciones`, `Backend/app/modules/contabilidad/cierre_diario_repository.py` |
| Integración de fin de día | `Backend/app/modules/caja/fin_de_dia.py`, `Backend/app/modules/caja/interbancarias_fin_dia.py` |
| Contratos, criterios y documentación | `Backend/contract/interbancarias.json`, `Backend/docs/E7-interbancarias-*.md`, `Backend/docs/E7-12-consulta-fin-dia.md`, `Backend/docs/E7-matriz-habilitacion.md` |
| Migraciones y verificadores | `Backend/migrations/{cooperativa,seguridad}`, `Backend/scripts/sql/verificacion/e7_interbancarias_*.sql`, `Backend/scripts/sql/e7/interbancarias_ssms` |
| Pruebas de backend y SQL local | `Backend/tests/{unit,integration}/test_e71[45]_*.py`, `test_e7_fase6.py`, `test_e7_paquete_ssms_sql_local.py` |

## Preparación de commits

La [revisión final previa a commits](E7-interbancarias-revision-final.md) detalla los cuatro commits propuestos, sus archivos y dependencias.

La revisión de duplicación mantiene un motor contable, una cola durable y un registro de aprobación reutilizados. El código de auditoría específico de órdenes, lotes y líneas conserva su objetivo y metadatos, con SQL parametrizado.
