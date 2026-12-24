# E9-03 · Buró de crédito

En **Clientes → Buscar clientes → Ficha → Buró de crédito**, el asesor puede consultar el buró si el titular tiene consentimiento registrado. Los roles existentes `ASESOR` y `ADMIN` usan el mismo alcance de agencia que otras operaciones. El reporte muestra su origen y vigencia y queda en solo lectura.

`POST /api/v1/creditos/buro/consultas` recibe `idCliente` y `consentimientoTitular: true`. Devuelve **201** al guardar un reporte y **200** al reutilizar el vigente. `GET /api/v1/creditos/clientes/{idCliente}/buro/vigente` lee el reporte vigente. La consulta y la lectura verifican el consentimiento de E5-06. Si falta, devuelven **422** `CONSENTIMIENTO_REQUERIDO`. Una lectura sin reporte vigente devuelve **404** `BURO_SIN_REPORTE_VIGENTE`. Si el proveedor falla, el POST devuelve **503** `BURO_NO_DISPONIBLE` y no guarda un reporte.

El módulo `BuroCredito` contiene los parámetros `CRE_BURO_ADAPTADOR=simulado` y `CRE_BURO_VIGENCIA_DIAS=30`. La fecha de consulta cuenta como primer día y el último día también es válido. El historial anterior se conserva con su origen desconocido. E9-04 puede usar `exigir_reporte_vigente` en la transacción que registre la solicitud.

Para usar el proveedor simulado en un laboratorio con datos sintéticos, configure
`APP_ENV=development`, ambas bases SQL en servidores locales y
`CRE_BURO_SIMULADO_HABILITADO=true` (por defecto es `false`). Fuera de ese
laboratorio, la consulta, la lectura y el registro de solicitudes solo aceptan
reportes vigentes de origen `Servicio`. Los reportes simulados existentes se
conservan como historial. Mientras el adaptador configurado sea `simulado`,
el POST fuera del laboratorio devuelve `503 BURO_NO_DISPONIBLE` si falta un
reporte de servicio vigente.

## Migraciones y despliegue

Las bases deben tener las estructuras de clientes, parámetros y auditoría de E0-08/E0-09 y E5-06. E9-02 puede integrarse de forma independiente.

1. En **CooperativaDB**, aplicar [`202611292300_creditos_buro.up.sql`](../migrations/cooperativa/202611292300_creditos_buro.up.sql).
2. En **SeguridadDB**, aplicar [`202611292300_creditos_buro_evento.up.sql`](../migrations/seguridad/202611292300_creditos_buro_evento.up.sql).
3. Desplegar el backend y luego el frontend.

Si se aplica desde SSMS, seleccionar la base indicada en cada pestaña. En la pestaña de CooperativaDB, ejecutar lo siguiente antes de correr el archivo completo.

```sql
EXEC sys.sp_set_session_context @key = N'migration_database', @value = N'CooperativaDB';
```

En la pestaña de SeguridadDB, ejecutar lo siguiente antes de correr el archivo completo.

```sql
EXEC sys.sp_set_session_context @key = N'migration_database', @value = N'SeguridadDB';
```

El ejecutor del repositorio prepara ese contexto y registra los archivos en la bitácora. Con SSMS, el contexto se mantiene en la misma conexión y la ejecución manual no registra entradas en ella.
