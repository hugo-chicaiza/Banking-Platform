# E9-08 #31 — estructura base de crédito

El productor usa el canal SIS. Registra crédito, cuotas, abono neto, SOLCA, retención cuando aplica, asiento por bandas, comprobante y plan final. El reverso exige aprobación por la cola institucional y se limita al día contable del desembolso.

## Orden en SSMS

Partir del esquema de E9-01, E9-06 y E9-07 ya verificado en el entorno. Mantener una pestaña por base y establecer el contexto de sesión en cada una.

| Orden | Base | Archivo |
| --- | --- | --- |
| 1 | CooperativaDB | [202612031700_e908_credito](../migrations/cooperativa/202612031700_e908_credito.up.sql) |
| 2 | CooperativaDB | [202612031710_e908_plan_estructurado](../migrations/cooperativa/202612031710_e908_plan_estructurado.up.sql) |
| 3 | CooperativaDB | [202612031720_e907_validacion_evidencia](../migrations/cooperativa/202612031720_e907_validacion_evidencia.up.sql) |
| 4 | CooperativaDB | [202612031730_e908_reverso](../migrations/cooperativa/202612031730_e908_reverso.up.sql) |
| 5 | SeguridadDB | [202612031731_e908_reverso](../migrations/seguridad/202612031731_e908_reverso.up.sql) |
| 6 | CooperativaDB | [202612031740_e908_reconstruccion_historica](../migrations/cooperativa/202612031740_e908_reconstruccion_historica.up.sql), tras la prevalidación |
| 7 | CooperativaDB | [202612031750_e907_consentimiento_seguro](../migrations/cooperativa/202612031750_e907_consentimiento_seguro.up.sql) |
| 8 | CooperativaDB | [202612031751_e907_consentimiento_plan](../migrations/cooperativa/202612031751_e907_consentimiento_plan.up.sql) |

Antes de la reconstrucción, cotejar cada desembolso y sus auxiliares con el mayor mediante los guiones de prevalidación y conciliación. La reclasificación se ejecuta por E2-01 con asiento aprobado. Antes de habilitar el flujo, verificar el tipo y canal SIS, la plantilla vigente y el mapeo de cartera por tramo, las fuentes institucionales de evidencia y los permisos efectivos de desembolso, reverso y validación. Certificar un desembolso positivo, la segregación, el reintento, el reverso y la conciliación histórica en QA.

## CooperativaDB

1. En SSMS seleccione CooperativaDB y confirme la conexión con el bloque siguiente.
2. En esa misma pestaña ejecute el archivo [202612031700_e908_credito.up.sql](../migrations/cooperativa/202612031700_e908_credito.up.sql).
3. Ejecute las consultas posteriores.

```sql
IF DB_NAME() <> N'CooperativaDB'
    THROW 57680, 'La base debe ser CooperativaDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
```

```sql
SELECT
    OBJECT_ID(N'Credito.Credito', N'U') AS Credito,
    OBJECT_ID(N'Credito.CreditoEvento', N'U') AS Historial,
    OBJECT_ID(N'Credito.trg_CreditoEvento_Inmutable', N'TR') AS TriggerHistorial,
    COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') AS VinculoCuota,
    COL_LENGTH(N'Credito.CreditoDesembolso', N'MontoNeto') AS MontoNeto;
SELECT name, is_disabled, is_not_trusted
FROM sys.foreign_keys
WHERE name IN ('FK_CreditoCuota_Credito', 'FK_CreditoDesembolso_Credito');
SELECT name, is_unique, is_disabled, filter_definition
FROM sys.indexes
WHERE name IN ('UX_E908_Cuota_CreditoNumero', 'UX_E908_Desembolso_Credito');
```

Se esperan cinco valores no nulos en la primera consulta, dos FK habilitadas y confiables, y dos índices únicos habilitados que excluyen filas legadas sin crédito vinculado. No hay bloque para SeguridadDB en esta migración.

El bloque se ejecutó dos veces en SQL Server Developer aislado. Añade columnas y claves sin transformar los desembolsos históricos. Puede tomar bloqueos de esquema al crear índices y validar restricciones. Ejecutar en ventana de mantenimiento una vez aprobada la integración.

La reversión de esta estructura solo procede antes de que existan créditos, eventos o vínculos de cuotas y desembolsos. Después de comenzar operaciones, conservar las filas y corregir hacia adelante. El ensayo QA confirmó que revertir la transacción del productor elimina el crédito, el resumen, las cuotas y el evento nuevos.

## Reparto y datos históricos

La versión institucional CREDITO_DESEMBOLSO_CUENTA contabiliza neto y SOLCA. El productor entrega al motor el reparto de cartera por auxiliar y comprueba que suma el capital contractual. La prueba positiva debe verificar cada tramo y la cuenta destino. La reconstrucción histórica requiere validar desembolsos, capital pendiente, vencimientos, auxiliares vigentes y el asiento de reclasificación E2-01.

## Plan estructurado versionado

En CooperativaDB, después de verificar la estructura base, el paquete incluye
[202612031710_e908_plan_estructurado.up.sql](../migrations/cooperativa/202612031710_e908_plan_estructurado.up.sql).
Agrega PlanEstructurado a Credito.CreditoPlanDocumento. Conserva sin cambios los PDF y versiones anteriores.
Los planes previos a esta migración mantienen NULL y requieren una regularización explícita con el plan
aprobado verificable antes de desembolsar. No se recalculan silenciosamente con tasas o seguros actuales.

```sql
SELECT COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PlanEstructurado') AS Columna,
       OBJECT_ID(N'Credito.CK_E908_PlanEstructurado', N'C') AS Restriccion;
```

Se esperan dos valores no nulos. Se ejecutaron dos aplicaciones sobre la copia SQL aislada.
El retroceso de esquema solo procede si la columna no contiene instantáneas que deban conservarse.
En una reversión de aplicación, conservar la columna y sus datos para verificar las versiones publicadas.

## Validación independiente de evidencia

En CooperativaDB, el tercer script en orden es
[202612031720_e907_validacion_evidencia.up.sql](../migrations/cooperativa/202612031720_e907_validacion_evidencia.up.sql).
Requiere que exista Credito.CreditoEvidenciaDesembolso de E9-07. Añade ValidadoPor y ValidadoUTC.
Los registros anteriores quedan pendientes. Si se revierte el código, conservar las validaciones registradas.

```sql
SELECT COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso', N'ValidadoPor') AS Actor,
       COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso', N'ValidadoUTC') AS FechaUTC;
SELECT name, is_disabled, is_not_trusted
FROM sys.check_constraints
WHERE name=N'CK_E908_ValidacionEvidencia';
```

Se esperan ambos tamaños no nulos y la restricción habilitada y confiable.
El ensayo en SQL aislado conservó las validaciones anteriores y rechazó el desembolso con garantía faltante.
La habilitación requiere validar el recorrido positivo con el catálogo SIS, la evidencia institucional y el mayor contable del entorno.

## Reverso autorizado

Después de las migraciones de expedientes y validaciones, aplicar
[202612031730_e908_reverso.up.sql](../migrations/cooperativa/202612031730_e908_reverso.up.sql)
en CooperativaDB. La cuota admite CANCELADA y sus estados anteriores.
Después, en SeguridadDB con SESSION_CONTEXT migration_database=SeguridadDB,
[202612031731_e908_reverso.up.sql](../migrations/seguridad/202612031731_e908_reverso.up.sql)
registra CRE-REVERSO (ejecución SUPERVISOR, aprobación cre-desembolsar:reversar).

```sql
-- CooperativaDB
SELECT name, is_disabled, is_not_trusted
FROM sys.check_constraints WHERE name='CK_E908_CreditoCuota_Estado';
-- SeguridadDB, en su propia pestaña
SELECT CodigoTransaccion,Estado,BaseObjetivo,PermisoAprobacion,EsSensible
FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CRE-REVERSO';
```

Se espera una restricción habilitada y confiable y una sola operación activa con permiso
cre-desembolsar:reversar. Ambas migraciones se ensayaron dos veces. La reversión técnica
debe conservar los estados y sucesos ya generados. Deshabilitar nuevas solicitudes de reverso
antes de cualquier retroceso de aplicación.

El guion de [prevalidación histórica](../scripts/sql/e908/prevalidar_historico.sql)
es exclusivamente de lectura y se probó en el laboratorio. Si la consistencia es correcta,
aún debe verificarse el capital pendiente por auxiliar y fecha contable y ensayarse el asiento
de reclasificación. Este documento no es todavía autorización de ejecución sobre Azure.

## Reconstrucción histórica en CooperativaDB

Después de las migraciones de estructura y reverso, el archivo
[202612031740_e908_reconstruccion_historica.up.sql](../migrations/cooperativa/202612031740_e908_reconstruccion_historica.up.sql)
crea la entidad Credito a partir del contrato existente, con un evento de reconstrucción. Se vincula por la
clave única IdSolicitud y conserva intactos desembolsos, transacciones, cuotas y saldos previos.

Ejecutar primero el diagnóstico de solo lectura. Una inconsistencia de montos, cliente, cuenta, subproducto
o múltiples desembolsos activos aborta la reconstrucción. Después revisar:

```sql
SELECT c.IdSolicitud,c.Estado,c.CapitalPendiente
FROM Credito.Credito c
WHERE EXISTS (SELECT 1 FROM Credito.CreditoEvento e
              WHERE e.IdCredito=c.IdCredito AND e.TipoEvento='Migracion')
ORDER BY c.IdSolicitud;
```

En QA se ensayaron cuatro solicitudes ficticias, una con cuota vencida. Cada una se reconstruyó una vez,
los vínculos y las filas históricas previas se conservaron y el reintento generó cero filas.
El ensayo se revirtió en la transacción externa de la prueba. Aún falta la conciliación de auxiliares y
el asiento aprobado de reclasificación histórica. Este bloque por sí solo no se debe ejecutar en Azure.
