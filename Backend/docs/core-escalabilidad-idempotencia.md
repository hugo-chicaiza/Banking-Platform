# Idempotencia y numeración del core · primera corrección

La rama local `fix/core-escalabilidad-idempotencia` está preparada sobre `origin/develop` en `a058efa8`. La validación utiliza restauraciones desechables de SQL Server, datos sintéticos y SQLAlchemy/PyODBC.

## Causa y corrección

La búsqueda de idempotencia en E7-01 compara `IdCanal` (int) y `ClaveIdempotencia` (varchar(64)). Para registros antiguos también compara `RegistroUnico` (char(12)) si la clave moderna es nula. Las dos columnas de texto tienen colación `SQL_Latin1_General_CP1_CI_AS` en la copia medida. El parámetro que llegaba al motor era `nvarchar(24)` para la clave de doce caracteres. SQL Server aplicaba conversiones sobre ambas columnas. En el plan de la auditoría se observaron escaneo de `PK_Transaccion`, advertencia de conversión y DOP 10. El archivo de `system_health`, filtrado por la copia, mostró bloqueos de página de Transaccion y un intercambio `e_waitPipeGetRow`. La carga había atribuido la mayoría de esperas a la consulta de clave, que se ejecuta antes de los bloqueos de titular, cuentas, numeración y contabilización.

Se probó declarar `VARCHAR` en SQLAlchemy. PyODBC aún envió el `str` como Unicode en el plan real. La corrección convierte el parámetro ASCII al tipo de la columna dentro de SQL. Conserva `IdCanal`, la consulta moderna y el fallback histórico, `UPDLOCK,HOLDLOCK` y ambos índices únicos. Los valores fuera de la longitud o del alfabeto de la ruta normal usan la comparación anterior, para evitar truncamiento o sustitución de caracteres. Las pruebas comprueban la repetición, la consulta histórica y la ausencia de coincidencias por prefijo o en otro canal. [SQLAlchemy y setinputsizes de PyODBC](https://docs.sqlalchemy.org/en/20/dialects/mssql.html#pyodbc)

El numerador conserva la validación completa del secuencial en la fecha de sistema. Un valor inválido sigue bloqueando la numeración. La migración de CooperativaDB añade un índice no único de `FechaSistema,Secuencial` que incluye STAN y otro índice no único filtrado de RRN. Antes de añadirlos, se verificó que el laboratorio tenía el índice de fecha **contable**, el índice por comprobante y los de idempotencia, y carecía de estos accesos por fecha **de sistema** y RRN. Se separan las tres comprobaciones de colisión con `EXISTS`, se convierten sus parámetros y se mantiene el mismo ámbito de cada identificador. El contador diario y el comprobante por agencia y canal conservan semántica transaccional. El formato, topes, fechas, reglas de rollback y ámbito permanecen iguales.

## Cómo se mide

La carga usa los servicios reales de depósito, retiro y transferencia interna, con reloj contable y actores de laboratorio. En la mezcla de referencia, cuatro trabajadores ejecutan 15 operaciones cada uno sobre cuentas disjuntas en dos agencias. La ampliación usa 1, 4, 8, 16 y 32 trabajadores, con jornadas independientes. Tiene muestras específicas de cuentas distintas en una agencia y de una cuenta compartida. La latencia incluye la adquisición de conexión. El p95 de conexión incluye la espera del pool, conexión nueva o validación del socket. El pool configurado para la carga replica los valores predeterminados de SQLAlchemy en el backend (5 base, 10 extra, 30 s de espera).

El p99 de estas muestras es su extremo superior y no estima capacidad productiva. La consulta de DMV observa esperas y bloqueos de la copia con una cadencia objetivo de 100 ms. El p95 de transacción llega hasta el inicio de commit o rollback en el cliente. La CPU, duración y lecturas de consultas aisladas proceden de ejecuciones reales en la caché de planes, después de ejecutar ambas formas en la misma copia. Para reproducir el acceso por PK del numerador previo se fuerza ese índice **en la sonda comparativa**. El backend no fuerza índices ni modifica paralelismo o aislamiento.

Las filas históricas añadidas a `Transaccion` son rechazadas sintéticas de una cuenta de control. El libro se amplía por separado con asientos sintéticos balanceados y dos movimientos por asiento en fechas contables abiertas. Así se preservan saldos de clientes y se distingue volumen histórico, actividad del día y concurrencia. La distribución y escala del libro siguen siendo una aproximación local.

Desde `Backend`, con la guardia de laboratorio y el entorno de Python activos:

```powershell
python -B "$env:USERPROFILE/.claude/tools/banking-platform/pruebas_locales.py" --env E7_CORE_ESCALABILIDAD_LOCAL=1 -q -s tests/integration/test_core_idempotencia_rendimiento_sql_local.py
```

La regresión estándar obtuvo **8.383 aprobadas y 84,57 %**. La suite con SQL local habilitado para E0-08, E7-02 y E7-12 obtuvo **8.411 aprobadas y 84,65 %**. Ruff, formato, Pyright y Bandit pasaron. La sonda dirigida confirmó un solo crédito y asiento ante dos depósitos con la misma clave concurrente, búsqueda histórica, guardia ante secuencial inválido, reserva repetible después de rollback e índices reversibles.

Los resultados del párrafo anterior y las tablas históricas de este informe corresponden a la primera corrección sobre `a6d744b3`. Al actualizar la base a `a058efa8`, que incorpora ATM E10, se comprobaron 164 pruebas críticas de ATM, caja, repositorio y D10. En el perfil actualizado del millón, la mezcla de cuatro trabajadores completó **60/60 operaciones, sin SQL 1205**. La consulta de idempotencia registró **5 lecturas lógicas** y dos búsquedas por índice frente a 36.756 lecturas de la consulta anterior. La sonda de publicación repitió los planes, la idempotencia, la integridad financiera y la reversión en SQL local.

La verificación final sobre `a058efa8` registró **8.412 pruebas aprobadas, 885 omitidas y 84,40 % de cobertura**, sobre un mínimo de 84 %. Pasaron Ruff (formato y lint), Pyright y el comando de Bandit de Backend CI. La sonda SQL optativa pasó por separado.

### Planes del driver con un millón de transacciones

| Consulta | Operadores antes → después | Lecturas lógicas | CPU SQL (ms) | Duración SQL (ms) |
| --- | --- | ---: | ---: | ---: |
| Idempotencia | Scan agrupado, DOP 10 → dos Index Seek, DOP 1 | 36.767 → 5 | 1.154,811 → 0,224 | 270,353 → 0,224 |
| Secuencial diario | Scan agrupado de referencia, DOP 10 → Index Seek por fecha, DOP 1 | 36.767 → 8 | 378,528 → 2,781 | 209,833 → 2,782 |
| Colisiones de identificadores | Tres Index Seek en el plan corregido | 15 | 2,167 | 2,168 |

La conversión de idempotencia desapareció de las columnas indexadas. Los dos índices de búsqueda son el único filtrado por canal y clave y el único por registro histórico. La validación del dígito diario aún convierte el secuencial para calcular el máximo. Esa conversión ocurre dentro del rango de fecha que devuelve el índice nuevo. El número de rondas SQL por operación apenas cambia. Los ahorros vienen del trabajo de cada consulta y del alcance de su bloqueo.

### Comparación de la mezcla original

| Población | Éxitos antes → después | SQL 1205 antes → después | Éxitos/s antes → después | P95 (s) antes → después |
| --- | ---: | ---: | ---: | ---: |
| Alrededor de 4.000 filas | 60/60 → 60/60 | 0 → 0 | 3,83 → 4,57 | 1,85 → 1,41 |
| Alrededor de 104.000 filas | 60/60 → 60/60 | 0 → 0 | 0,70 → 3,94 | 7,89 → 1,58 |
| Alrededor de un millón, poca concentración diaria | 17/60 → 60/60 | 43 → 0 | 0,11 → 2,16 | 19,21 → 2,69 |
| Alrededor de un millón y 25.000 filas adicionales del día | 19/60 → 60/60 | 41 → 0 | 0,10 → 1,56 | 20,25 → 3,19 |

Las columnas de latencia incluyen solicitudes fallidas cuando las hubo. La corrida actual añadió hasta 125.000 asientos y 250.000 líneas contables sintéticas. También acumuló operaciones de las otras muestras entre etapas. En las dos etapas mayores había 1.004.451 filas totales con 661 del día, y 1.029.743 filas con 25.953 del día, respectivamente. Se mantuvieron el tamaño y mezcla de la muestra de referencia. La comparación más controlada de CPU y lecturas es la de las dos formas de consulta en la misma copia.

Con un millón, la misma cuenta presentó p95 de 6,04 s y SQL esperó principalmente por el titular en `PK_Cliente`. Las cuentas distintas en una sola agencia tuvieron p95 de 2,27 s. En dos agencias predominó nuevamente el app lock global después de la corrección. En el pulso de 32 trabajadores, el p95 de adquisición de conexión fue 14,32 s y 11/64 solicitudes devolvieron `NUMERACION_NO_DISPONIBLE`. La corrección de consultas reduce la contención previa y deja visible el límite de los recursos globales.

Con 25.953 filas de la fecha activa, la consulta del secuencial pasó de 37.688 a 99 lecturas y de 115,272 a 66,671 ms de duración. El trabajo continúa creciendo con la cantidad de secuenciales que debe validar en ese día. La búsqueda de idempotencia se mantuvo en cinco lecturas. El pulso de 32 trabajadores con la fecha activa obtuvo 42/64 operaciones exitosas, p95 de 25,37 s y p95 de conexión de 15,96 s. Las otras 22 devolvieron `NUMERACION_NO_DISPONIBLE`. La mayoría de las muestras de bloqueo en ese escenario correspondió a `Transacciones.Numeracion`.

### Matriz completa con la corrección

Se observaron 832 intentos, 779 éxitos y 0 SQL 1205 en la corrida completa. Las muestras de 16 y 32 trabajadores comprenden depósitos y retiros. Las muestras de 1, 4 y 8 incorporan también transferencias cuando se alcanza la tercera iteración. Las pruebas de cuatro trabajadores con la misma cuenta y misma agencia conservaron el mismo mix abreviado.

| Escenario | Éxito | Éxitos/s | p50 / p95 / p99 (s) | Transacción p95 (s) | Conexión p95 (s) | Bloqueo máx. observado (s) | Errores |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `base-4-distintas-dos-agencias` | 60/60 | 4,57 | 0,82 / 1,41 / 1,63 | 1,4 | 0,01 | 0,68 | — |
| `base-4-misma-cuenta` | 16/16 | 3,41 | 1,05 / 1,75 / 1,75 | 1,75 | 0,01 | 1,3 | — |
| `base-4-distintas-misma-agencia` | 16/16 | 4,76 | 0,67 / 1,19 / 1,19 | 1,18 | 0,01 | 0,6 | — |
| `base-1-distintas` | 12/12 | 5,23 | 0,16 / 0,31 / 0,31 | 0,31 | 0,02 | 0 | — |
| `base-8-distintas` | 24/24 | 4,36 | 1,63 / 2,36 / 2,39 | 2,35 | 0,02 | 2,08 | — |
| `base-16-distintas` | 32/32 | 4,55 | 3,15 / 3,58 / 6,88 | 3,51 | 0,02 | 2,9 | — |
| `base-32-distintas` | 64/64 | 4,78 | 3,27 / 8,91 / 12,88 | 3,43 | 5,79 | 3,24 | — |
| `100k-previas-4-distintas-dos-agencias` | 60/60 | 3,94 | 0,95 / 1,58 / 1,93 | 1,57 | 0,01 | 1,07 | — |
| `100k-previas-1-distintas` | 12/12 | 3,27 | 0,32 / 0,49 / 0,49 | 0,48 | 0 | 0 | — |
| `100k-previas-8-distintas` | 24/24 | 3,29 | 2,36 / 3,21 / 3,44 | 3,2 | 0,01 | 2,45 | — |
| `100k-previas-16-distintas` | 32/32 | 3,67 | 3,43 / 5 / 5,75 | 4,8 | 0,02 | 3,94 | — |
| `100k-previas-32-distintas` | 60/64 | 3,12 | 4,85 / 13,58 / 18,71 | 5,31 | 9,33 | 4,87 | `NUMERACION_NO_DISPONIBLE` (4) |
| `1m-previas-4-distintas-dos-agencias` | 60/60 | 2,16 | 1,7 / 2,69 / 3,68 | 2,68 | 0,01 | 1,46 | — |
| `1m-previas-4-misma-cuenta` | 16/16 | 1,06 | 2,89 / 6,04 / 6,04 | 6,03 | 0,01 | 4,53 | — |
| `1m-previas-4-distintas-misma-agencia` | 16/16 | 2,68 | 1,21 / 2,27 / 2,27 | 2,26 | 0,01 | 0,8 | — |
| `1m-previas-1-distintas` | 12/12 | 1,4 | 0,59 / 1,4 / 1,4 | 1,4 | 0 | 0 | — |
| `1m-previas-8-distintas` | 24/24 | 2,73 | 2,11 / 4,31 / 4,59 | 4,3 | 0,02 | 1,85 | — |
| `1m-previas-16-distintas` | 32/32 | 2,19 | 4,79 / 8,51 / 11,56 | 8,49 | 0,03 | 6,06 | — |
| `1m-previas-32-distintas` | 53/64 | 2,07 | 5,66 / 20,33 / 24,79 | 7,67 | 14,32 | 6,73 | `NUMERACION_NO_DISPONIBLE` (11) |
| `1m-previas-25k-dia-4-distintas-dos-agencias` | 60/60 | 1,56 | 2,49 / 3,19 / 3,89 | 3,17 | 0,01 | 2,29 | — |
| `1m-previas-25k-dia-1-distintas` | 12/12 | 0,92 | 0,83 / 2,84 / 2,84 | 2,84 | 0 | 0 | — |
| `1m-previas-25k-dia-8-distintas` | 19/24 | 1,24 | 4,88 / 6,27 / 7,9 | 6,24 | 0,01 | 4,97 | `NUMERACION_NO_DISPONIBLE` (5) |
| `1m-previas-25k-dia-16-distintas` | 21/32 | 1,37 | 5,52 / 9,16 / 9,91 | 9,14 | 0,04 | 4,98 | `NUMERACION_NO_DISPONIBLE` (11) |
| `1m-previas-25k-dia-32-distintas` | 42/64 | 1,29 | 6,02 / 25,37 / 26,96 | 10,44 | 15,96 | 7,07 | `NUMERACION_NO_DISPONIBLE` (22) |

La verificación final cerró con cero diferencias de saldo, asientos descuadrados, identificadores repetidos y cardinalidades incorrectas de movimientos en los casos observados. El criterio provisional del millón con cuatro trabajadores se cumple. El riesgo de saturación del numerador permanece **alto** en ráfagas con una jornada voluminosa. Las tasas observadas corresponden al equipo local, al patrón de llegada controlado y al libro sintético. No certifican capacidad sostenida de producción.

## Migración y reversión

En CooperativaDB, aplicar `202612131000_core_numeracion_busquedas.up.sql` después de las migraciones previas de esa base. La última migración anterior del árbol es `202612121410_d10_funcion_caja_transferencia.up.sql`. El ejecutor debe fijar `migration_database` al nombre de la base destino en la misma sesión. Para revertir, usar `202612131000_core_numeracion_busquedas.down.sql`, que elimina los dos índices creados por el `up`. La sonda de publicación aplica dos veces el `up` y luego dos veces el `down` en una copia.

| Archivo | SHA-256 |
| --- | --- |
| `202612131000_core_numeracion_busquedas.up.sql` | `E32659C131582D2F51A2C1814750CED8AEAAB29C00834A6EBE9C9C1AAF9ED799` |
| `202612131000_core_numeracion_busquedas.down.sql` | `A088855BBA3A813B3C0AA5391140F14989D15369147A97C2F3673D2BAAFB3A21` |

En bases voluminosas se debe dimensionar el espacio de ambos índices y del log, y prever el bloqueo DDL durante la creación. La migración usa el modo ordinario para mantener compatibilidad de edición.

## Propuesta de AC-01

El orden observado en el ciclo monetario de E7-01 es búsqueda de idempotencia, contexto de ventanilla, titular y cuentas ordenadas, numerador transaccional y contabilización. Las cuentas y el rol contable conservan validación al escribir. `Transacciones.Numeracion` es global por base y se retiene hasta el commit. `Contabilidad.ContabilizarAsiento` es otro bloqueo global. Los comparten otros productores, incluidos cierres, bóveda, reversos y consumidores de AC-01. El número de asiento usa un prefijo de fecha y agencia, así que tiene un ámbito lógico más estrecho que el bloqueo global. El procedimiento de saldos también toca ancestros contables compartidos.

Antes de modificar AC-01, medir por separado la posesión de sus bloqueos y el tiempo de sus procedimientos. Inventariar todos los escritores, cierres y reversos, y establecer un orden único de adquisición. Prototipar un numerador persistente al **mismo** ámbito autorizado y una exclusión por fecha/agencia para el número de asiento. Mantener el bloqueo de fecha y período contra cierres y el orden común de cuentas contables afectadas. Verificar colisiones, rollbacks y recuperación tras reinicios. Si la institución permite discontinuidades, medir la diferencia entre una secuencia y una reserva transaccional. Para la secuencia transaccional actual, el diseño alternativo es un contador diario reconciliado con todos los productores y una entrada de importación explícita que preserve el máximo histórico y su validación. La transición exige un inventario de escritores, un sembrado bajo exclusión y una política de discontinuidades aprobada. La fase actual no cambia el ámbito ni el motor de AC-01.

La siembra contable sintética mostró otra advertencia para un futuro AC-01 por conjuntos. Al cambiar 10.000 estados juntos, el disparador de cierre diario consumía más de 128 s de CPU y 168 millones de lecturas lógicas en la proyección local. Para la siembra se acotaron los bloques a 500 y se mantuvo activo el disparador. Esa medición corresponde a la preparación del historial, fuera de los tiempos de las solicitudes, y obliga a revisar su plan si en otra fase se agrupan escrituras financieras.
