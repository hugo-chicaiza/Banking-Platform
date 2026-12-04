# E4-01 · Matriz de cierre

| Criterio del #380 | Evidencia | Pendiente |
| --- | --- | --- |
| 1. Depósito VENT de USD 100 | CAJ-09 pasó en SQL Server local. Comprueba el asiento, sus líneas y su vínculo con la transacción de ventanilla. | Certificación operativa en el ambiente destino. |
| 2. Plantilla inexistente y rollback | La matriz elimina por rollback la transacción de prueba y verifica `PLANTILLA_NO_DEFINIDA`. Cada familia también comprueba rollback de líneas, saldos y evento. | Validado localmente con #628 integrado. |
| 3. Idempotencia | Reintento por familia y dos productores concurrentes con la misma clave en SQL Server. Un asiento y un evento. | Validado localmente con #628 integrado. |
| 4. Comisión cero | Dos líneas para el principal. Las 34 familias verifican deltas de hojas y de grupos ficticios. La regresión de #628 verifica jerarquías de naturaleza mixta. | Verificar la operación real por cada productor que se habilite. |
| 5. Prueba por tipo | `e401-matriz-sql.yml` ejecuta las 34 familias identificadas. Incluye ATM faltante y desembolso en una banda con USD 2.487,50 de principal y USD 12,50 de SOLCA. | Conciliar con el texto oficial de §5.3. El inventario verificable y la cobertura de sus productores son evidencias distintas. |
| 6. Reverso en fecha posterior | SQL verifica fecha, vínculo y líneas espejo con el período original cerrado. Comprueba que el original solo cambia a `REVERSADO` y conserva sus líneas. La copia conjunta con E7-08 valida además el reverso tras un cierre formal E4-06. | Integrar el productor E7-08 y certificar su activación. |
| 7. Segundo reverso con 409 | SQL verifica `ASIENTO_YA_REVERSADO` al repetir contra el original ya reversado. E7-08 verifica `YA_REVERSADA` para una segunda solicitud. | La publicación del contrato HTTP de reversos corresponde a E7-08. |
| 8. Vigencia efectiva | SQL verifica la v1 dentro de su fecha y la v2 una vez vigente. | Incorporar la ejecución al check al publicar la rama. |

La matriz usa una base de nombre aleatorio, creada para el ensayo. Parte de la proyección SQL de Bóveda, instala las migraciones AC-01, la bandeja de auditoría y las FK, y agrega cuentas, agencias y fechas ficticias. No depende de una exportación, de Azure ni de un archivo de credenciales. Para ejecutarla en SQL Server local en Windows, establecer `E401_SQL_PRUEBAS=1` y ejecutar `python -m pytest -q Backend/tests/integration/test_e401_matriz_sql.py` desde la raíz. En GitHub Actions el job usa autenticación SQL del contenedor.

Las 34 familias de `Backend/tests/integration/e401_familias.json` aparecen por código exacto en `MATRIZ_MAESTRA_CONTABLE.md`. Esta comprobación acredita presencia en la matriz del repositorio. #380 remite al documento oficial del módulo 2, §5.3, cuyo contenido aún se requiere para comprobar exhaustividad y ejemplos normativos. El motor cubre resolución, vigencia, idempotencia, asiento y reverso contable. Los productores de Caja, Bóveda, Aportes, Crédito y Redes deben validar sus reglas de negocio, aportar los roles y montos y ejecutar el motor dentro de su propia transacción.

El reensayo sobre la copia de integración basada en `6f31c4f3`, con la migración de Julián activa en el SQL desechable, pasó los 42 casos. Incluye las 34 familias, regresión de saldos, vigencias, reverso, concurrencia y rollback de auditoría. El criterio 5 queda condicionado a contrastar el conjunto con §5.3 oficial. Los criterios que exigen la transacción o la respuesta HTTP de un productor también requieren el ensayo de dicho productor.

La rama independiente se actualizó a `648b20b1`, que incluye E2-01 mediante #641. No hubo archivos solapados ni prefijos repetidos por base. En la revisión de Azure Dev en lectura se confirmaron `SoloAutomatica=1` en `21011005`, los dos disparadores de E2-01, la bandeja de auditoría y el procedimiento de saldos. No se encontraron las dos FK de E4-01 ni los dos códigos de evento. Tampoco se encontraron referencias huérfanas en los campos que recibirán las FK.

Se buscó la sección 5.3 en el árbol y el historial Git, la búsqueda de archivos del repositorio en GitHub y los documentos del proyecto disponibles de forma local. #380 cita la sección, pero no contiene su texto. El criterio 5 continúa pendiente de cotejar las 34 familias y sus ejemplos con el documento oficial.

La suite completa pasó **6.957 pruebas**, con 609 casos omitidos por sus condiciones de ejecución y **84,48 %** de cobertura sobre el mínimo de 84 %. Al habilitar SQL Server local se ejecutaron aparte **45 pruebas**, incluidas la matriz de 42 casos, dos recorridos de ventanilla y la regresión de E2-01. Pasaron Ruff, compilación de Python, Pyright, Bandit, Gitleaks sobre el diff y la auditoría de dependencias.

### PR y ejecución manual

**Título**

E4-01 (#380) · Integrar auditoría, claves foráneas y matriz SQL del motor contable

El PR registra los eventos `CON_ASIENTO_AUTOMATICO` y `CON_CONTROL_DESCUADRE`, añade las FK de `AsientoContable.IdTransaccion` y `Comisiones.IdCuentaContableIngreso` y ejecuta en CI una matriz de 34 familias sobre SQL Server desechable. El retiro VENT selecciona la plantilla vigente `RET_EFECTIVO_CAJA`. La rama parte de develop con #628 y #641 incorporados. La certificación del criterio 5 queda pendiente del cotejo con §5.3. Referencia #380.

Primero se registra el catálogo de eventos en **SeguridadDB** con `202612031230_e401_eventos_asiento.up.sql`. Después se valida la integridad referencial en **CooperativaDB** con `202612031240_e401_referencias_contables.up.sql`. Configurar `migration_database` con la base de cada conexión conforme a los scripts. Verificar con `Backend/scripts/sql/verificacion/e401_cierre_seguridad.sql` y `e401_cierre_cooperativa.sql` antes de desplegar el backend.

En **CooperativaDB** también se aplica `202612031670_e401_totales_sin_aviso_null.up.sql`. Los dos agregados de `usp_ContabilizarAsiento` suman cero por cada línea del signo contrario. El `ISNULL` exterior sigue cubriendo el conjunto vacío. Así SQL Server conserva el cálculo y emite directamente el 51403 ante un descuadre, con `ANSI_WARNINGS` habilitado. En el [ensayo original de CI](https://github.com/hugo-chicaiza/Banking-Platform/actions/runs/47219160591), ODBC 18 en Linux presentó la advertencia 8153 como diagnóstico de la excepción. La prueba conserva la exigencia del 51403 y comprueba la auditoría, el rollback y la conservación de los saldos.

La comprobación de saldos calcula el signo esperado de cada ancestro de forma independiente. El ensayo previo de `CON_DEPOSITOS_NO_CUBIERTOS_ALTA` en una proyección E2-01 reprodujo #628. La matriz con la corrección de Julián pasó 42 ensayos locales, incluidos tres escenarios de regresión. La validación de saldos históricos queda fuera de esos ensayos ficticios.

## Migraciones y decisiones

- **CooperativaDB.** `202612031240_e401_referencias_contables` añade dos FK validadas por SQL Server, con columnas hijas anulables y sin cascada. En Dev, transacción es `bigint` de ambos lados y cuenta es `int` de ambos lados. La inspección no encontró huérfanos ni cascadas preexistentes hacia las dos tablas padre. Ejecutar primero el `down` de estas FK si se necesita revertir una migración base relacionada.
- **SeguridadDB.** `202612031230_e401_eventos_asiento` registra los códigos `CON_ASIENTO_AUTOMATICO` y `CON_CONTROL_DESCUADRE`. La contabilización encola el primero en CooperativaDB. Los intentos descuadrados se registran mediante la auditoría independiente de SeguridadDB.
- **Rol contable.** `PlantillaAsientoDetalle.CodigoRol` y el PK de `RolCuentaProducto` son `varchar(30)` con la misma intercalación en Dev. No hay referencias huérfanas y E4-03 comprueba el rol al validar la plantilla. Validar con E3-05 y E4-03 la aplicación de una FK para las líneas dinámicas y el efecto sobre la retirada de roles. La configuración vigente conserva `NULL` para líneas fijas y de comisión.
- **2105 y versiones históricas.** `2105` sigue imputable, con `SoloAutomatica=0`. Hace falta decisión de Contabilidad sobre asientos manuales. Las versiones v1 de `CAJA_DEPOSITO`, `DOT_CAJA`, `DEV_CAJA`, `DOT_ATM`, `CUENTAS_RETENCION`, `CUENTAS_LIBERACION` y `CUENTAS_RECLASIFICACION` tienen vigencia histórica desde 1900 y carecen de aprobador registrado. El tratamiento requiere una decisión verificable de Contabilidad y E4-03.
- **Pagos institucionales.** Dev registra tres asientos manuales contabilizados de `CONTA_PAGO_RETENCIONES` y dos de `CONTA_PAGO_SEGUROS`, sin versiones ni productor automático identificado. Confirmar el dueño del pago y el alcance de §5.3 antes de crear plantillas. Mantener separado el devengo de la prima.
- **#628.** El PR #633 de Julián está integrado en `origin/develop` desde `2fe70952`. Una consulta de solo lectura a Azure Dev confirmó que la definición de `usp_E401_AplicarSaldos` coincide con la migración, con normalización de espacios y de la forma `CREATE`. La regresión cubre valuación, patrimonio, jerarquía homogénea, convergencia en ancestro común, reintento, reverso y rollback. El workflow ejecuta esta regresión junto con la matriz y las pruebas concurrentes sobre SQL Server desechable. La migración corrige la aplicación de movimientos nuevos. Cualquier revisión de saldos históricos se tramita aparte.

Para ejecutar el mismo ensayo desde la raíz en PowerShell sobre SQL Server local:

```powershell
$env:E401_SQL_PRUEBAS = '1'
$env:E401_SQL_REGRESION_628 = '1'
$env:E401_SQL_MIGRACION_628 = '202612031320_contabilidad_aplicar_saldos_naturaleza.up.sql'
python -m pytest -q Backend/tests/integration/test_e401_matriz_sql.py
```

Sin `E401_SQL_MIGRACION_628`, el laboratorio carga la versión base del procedimiento. Esta opción permite reproducir #628 localmente.

## Compatibilidad con develop

El PR #632 de E4-09 usa AC-01 para la contribución, la prima y los depósitos no cubiertos. Su evento de negocio conserva su propio registro y el evento de asiento del motor comparte la transacción de CooperativaDB. El pago institucional de seguros sigue siendo un caso distinto de la prima.

## Bóveda

| Historia | Pendiente de su dueño |
| --- | --- |
| [E7-13 #63](https://github.com/hugo-chicaiza/Banking-Platform/issues/63) | Validar las familias de despacho y recepción del traslado junto con tránsito, retorno y faltantes. Dev ya tiene cuatro reglas históricas de traslado. Aprobar configuración bancaria y por agencia antes de habilitar provisión. Para excedente, aprobar la salida física y el abono bancario como etapas separadas. Certificar reservas, custodia y el enlace al asiento ante rechazos o reintentos. |
| [E7-17 #64](https://github.com/hugo-chicaiza/Banking-Platform/issues/64) | Completar el arqueo con contador, testigo distinto y tercer aprobador. Reutilizar las cuatro familias vigentes de faltante y sobrante y verificar que ajustar inventario, saldo y contabilidad siga siendo atómico. |

Fuentes: [E4-01 #380](https://github.com/hugo-chicaiza/Banking-Platform/issues/380), [#628](https://github.com/hugo-chicaiza/Banking-Platform/issues/628), [E7-08 #405](https://github.com/hugo-chicaiza/Banking-Platform/issues/405) y [comentario de Hugo sobre 2105](https://github.com/hugo-chicaiza/Banking-Platform/issues/380#issuecomment-7083571837).
