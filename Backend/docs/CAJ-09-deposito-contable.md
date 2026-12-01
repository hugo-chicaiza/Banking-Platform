# Depósito contable de ventanilla

CAJ-09 requiere la bandera institucional `FUNCION_CAJA_DEPOSITO` y los
parámetros de despliegue `CAJA_DEPOSITO_CANAL`, `CAJA_DEPOSITO_PAIS`,
`CAJA_DEPOSITO_MOVIMIENTO` y `CAJA_DEPOSITO_PROCESAMIENTO`. Sus valores
deben corresponder al canal activo, al país de origen, al movimiento de
ingreso de caja y al código de procesamiento institucional de seis dígitos.
El código institucional de ingreso para CAJ-09 es `DEPOSITO`. El
repositorio lo resuelve por código, estado activo y naturaleza de ingreso.
El prefijo de comprobante propuesto es `CAJA` y reutiliza el consecutivo
diario y el bloqueo transaccional de numeración.

El flujo usa el reloj SQL, el subproducto vigente de la cuenta y la
plantilla `CAJA_DEPOSITO`. Resuelve CAPITAL con la fecha contable y
vincula el asiento a la transacción y al movimiento de caja. Cuando la
autorización devuelve una comisión positiva, responde
`COMISION_DEPOSITO_NO_DISPONIBLE` y revierte la operación.

Ejemplo de reintento: repetir el POST con el mismo `registroUnico`, jornada
y cuerpo. El servidor devuelve el comprobante con HTTP 200 y
`Idempotent-Replay: true`. La creación responde HTTP 201.

## Validación con exportaciones institucionales

`Backend/scripts/sql/reconstruir_e7_exportaciones.ps1` crea dos bases
nuevas en SQL Server local a partir del DDL exportado. Conserva los
laboratorios anteriores y omite las identidades externas y la
configuración específica de Azure.

Cargar `Backend/tests/sql/e7_caj09_semilla_local.sql` en la base nueva.
Con `E7_CAJ09_EXPORTACION_SQL=1`, la prueba
`test_caj09_exportacion_sql_local.py` usa la ruta HTTP y el motor SQL
restaurado con una sesión ficticia. Verifica el mínimo de apertura, la
activación, el rollback sin plantilla y los reintentos concurrentes. Cada
ejecución crea una cuenta ficticia distinta y conserva el resultado para
su inspección local.
