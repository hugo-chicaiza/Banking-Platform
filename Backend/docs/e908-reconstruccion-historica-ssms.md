# E9-08: reconstrucción y conciliación histórica en SSMS

**Propósito:** corregir la relación de créditos históricos y dar al operador consultas seguras para detectar inconsistencias antes de escribir. Este paquete no crea asientos, no reasigna cuentas contables y no debe ejecutarse sin revisar los resultados del mayor.

## Defecto confirmado en `develop`

`Backend/migrations/cooperativa/202612031740_e908_reconstruccion_historica.up.sql` inserta `Credito.Credito` desde la solicitud y las cuotas legadas, pero no actualiza `Credito.CreditoDesembolso.IdCredito` ni `Credito.CreditoCuota.IdCredito`. La consulta previa de conciliación agravaba la omisión al filtrar `d.IdCredito IS NULL`, lo que excluía desembolsos después de que fueran vinculados y usaba `CapitalPendiente` para comparar contra el asiento original.

La corrección es forward-only: añade `202612071000_e908_historico_vinculos.up.sql`, que enlaza filas por `IdSolicitud` y asigna el FK `IdCredito` solo cuando la relación es inequívoca. También sustituye el diagnóstico contable para recorrer desembolsos activos/reversados y créditos, estén vinculados o no.

## Orden de ejecución

1. Antes de aplicar cualquier migración, ejecutar en solo lectura `Backend/scripts/sql/e908/prevalidar_historico.sql` y `Backend/scripts/sql/e908/diagnosticar_auxiliares_historicos_pre.sql` para revisar las tablas legadas y el mayor. Guardar los resultados para el responsable contable. No continuar con la reconstrucción si hay desembolsos múltiples, estado/monto/principal inconsistente, cuotas faltantes o transacciones/asientos no localizados sin evidencia.
2. Tras aplicar los bloques de esquema 1-5 (sin reconstruir datos), ejecutar en solo lectura `Backend/scripts/sql/e908/diagnosticar_historico_vinculos.sql` y `conciliar_auxiliares_historicos.sql`. Esos scripts necesitan la tabla y columnas `IdCredito` que crea el bloque 1. Exportar resultados para revisión contable. Antes del bloque 6, `CREDITO_NO_RECONSTRUIDO` es esperado solo para solicitudes aptas que `prevalidar_historico.sql` clasificó `VERIFICAR_AUXILIARES`; no avanzar si existen otras inconsistencias o importes/asientos no explicados con evidencia institucional.
3. Si los casos que bloquean la reconstrucción están resueltos y existe respaldo autorizado, ejecutar el bloque 6 (`202612031740_e908_reconstruccion_historica`) del paquete `Backend/docs/e9-paquete-migraciones-ssms.md`.
4. Repetir los tres diagnósticos de solo lectura. Confirmar crédito reconstruido, un solo desembolso exitoso, monto del crédito y suma de capital de cuotas compatibles, y evidencia contable. Los vínculos `IdCredito` nulos de las filas recién reconstruidas son esperados hasta el bloque 13; los vínculos cruzados, importes diferentes y problemas del mayor no son esperados. Si el bloque 6 informa error, detenerse y conservar el mensaje; su transacción se revierte.
5. Ejecutar bloques 7-12 del paquete consolidado según su orden/base.
6. En CooperativaDB, establecer/verificar `SESSION_CONTEXT` y ejecutar una sola vez `Backend/migrations/cooperativa/202612071000_e908_historico_vinculos.up.sql` (bloque 13 del paquete). No ejecutar de nuevo el bloque 6.
7. Repetir `diagnosticar_historico_vinculos.sql` y `conciliar_auxiliares_historicos.sql`. No declarar conciliado un crédito si las banderas contables permanecen activas.

En una pestaña de SSMS conectada a CooperativaDB, antes de cada migración protegida por contexto:

```sql
USE [CooperativaDB];
IF DB_NAME() <> N'CooperativaDB' THROW 57740, 'Confirme CooperativaDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
SELECT DB_NAME() AS BaseConfirmada,
       CONVERT(sysname,SESSION_CONTEXT(N'migration_database')) AS Contexto;
```

Ambas columnas deben ser `CooperativaDB`. Diagnósticos: permisos `SELECT` sobre tablas de Crédito y Contabilidad. Migración 13: además, `UPDATE` sobre `Credito.CreditoDesembolso` y `Credito.CreditoCuota`; no requiere DDL ni permiso de escritura en Contabilidad.

## Consultas y resultados esperados

- `diagnosticar_auxiliares_historicos_pre.sql` se ejecuta antes de aplicar E9. No usa la tabla `Credito.Credito` ni columnas `IdCredito`; resume movimientos/asiento del desembolso original. Para estados `REVERSADO` indica que hace falta la conciliación completa posterior, que incorpora los espejos. Las cuotas y su capital se informan en `prevalidar_historico.sql`. Es una fotografía de la fuente legada, no certifica todavía la relación crédito-FK.
- `diagnosticar_historico_vinculos.sql` muestra esquema/FK, una fila por desembolso activo o reversado, créditos sin exactamente un desembolso exitoso, cuotas sin crédito y duplicados. Antes de reconstruir, `CREDITO_NO_RECONSTRUIDO` puede aparecer para solicitudes elegibles; tras el bloque 13 se espera un `IdCreditoDesembolso` igual a `IdCreditoSolicitud`, cero cuotas sin vínculo/cruzadas y sin solicitudes duplicadas.
- `prevalidar_historico.sql` debe separar las solicitudes aptas (`VERIFICAR_AUXILIARES`) de los casos que detienen el bloque 6 (desembolso múltiple, estado/monto/principal inconsistente, falta de cuotas o subproducto/cuenta requeridos). Una fila apta todavía requiere revisión contable.
- `conciliar_auxiliares_historicos.sql` incluye todos los desembolsos `DESEMBOLSADO` y `REVERSADO`, incluso los ya vinculados, más créditos sin desembolso localizable. La primera salida señala vínculos, cuotas, transacción origen, asiento original/espejo y principal de cartera. La segunda salida detalla 1402/1404 por cuenta. Para un desembolso activo, el neto debe cuadrar con `MontoDesembolsado`; para uno reversado, el neto del asiento original y su espejo debe ser cero.
- Un asiento no localizado, descuadrado, reversado o en estado pendiente es una excepción para investigación del responsable contable. No se resuelve creando movimientos por diferencia ni asignando un asiento de otra transacción.

## Idempotencia, errores y recuperación

El bloque 13 usa una sola transacción con `XACT_ABORT`, aislamiento serializable y `UPDATE ... WHERE IdCredito IS NULL`. En repetición, con datos ya correctos, espera cero desembolsos y cero cuotas actualizadas, con `VinculosVerificados=1`. Si detecta referencias cruzadas, duplicidad o relaciones no inequívocas, lanza error y revierte la transacción; deténgase y guarde el error y las salidas de diagnóstico.

No hay migración `down`: quitar los vínculos volvería a dejar referencias válidas incompletas. Si el script ya confirmó y luego se descubre una asociación errónea, no borre ni cambie el FK manualmente; conserve evidencias y solicite una corrección contable/de datos aprobada, con copia de seguridad y revisión del DBA.

**Alcance de validación:** el SQL estático y las pruebas de contrato comprueban que los scripts relacionen y reporten los identificadores previstos. No se ejecutaron estos scripts en Azure ni se certificaron resultados de SSMS. Los resultados institucionales deben ser revisados por el operador antes de aprobar el cambio.
