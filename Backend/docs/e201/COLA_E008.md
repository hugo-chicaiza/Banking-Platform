# E2-01 · corte contable en la bandeja E0-08

Un CONTADOR con membresía WorkOS activa, vínculo institucional activo y permiso
`con-reclasificacion-preparar` puede solicitar el corte. Otro CONTADOR activo
con `con-reclasificacion-aprobar` puede revisar y decidir. E0-08 verifica que
sean personas distintas por sujeto WorkOS y por identificador interno.
ADMIN necesita también el rol CONTADOR y el permiso efectivo correspondiente.
La sesión debe tener seleccionada una agencia Matriz activa, como en el resto de
Contabilidad. Este control también se aplica a las consultas y decisiones de E2-01
en E0-08. La agencia del asiento forma parte del manifiesto.

## Contrato para el frontend

Todas las rutas tienen el prefijo `/api/v1`.

La interfaz del corte debe usar el contexto operativo de Matriz. Al cambiar de
agencia, actualizar la bandeja y cerrar cualquier manifiesto abierto. Si una
consulta o decisión directa devuelve `ACCESO_EXCLUSIVO_MATRIZ` (403), solicitar
la selección de Matriz. Las bandejas, notificaciones, indicadores, historial y
reporte APR-01 omiten los cortes E2-01 fuera de ese contexto. Las demás
operaciones de la bandeja conservan sus políticas de acceso y sus cuerpos de decisión.

1. Consultar `GET /contabilidad/cortes-e201/contexto` para obtener fecha
   contable, agencia Matriz, saldos de los cinco auxiliares, custodios,
   diferencias y cantidad de líneas de ahorro sin destino contable. Enviar
   `POST /contabilidad/cortes-e201` con `controlesFisicos` y
   `evidenciaConciliacion`. Cada control incluye `codigoAuxiliar`, `idCustodio`,
   `monto`, `fuente` y `evidencia`. El backend vuelve a consultar los saldos
   al congelar el manifiesto, genera `idCorte` y reserva `numeroAsiento` con el
   numerador contable. Enviar la misma cabecera `Idempotency-Key` y los mismos
   controles al reintentar. El 202 incluye los identificadores del corte, del
   plan y de la solicitud, la huella, la versión y el estado de E0-08. Usar
   otra clave para preparar un corte corregido. El manifiesto completo del
   contrato anterior está marcado como obsoleto durante la transición.
2. Abrir `GET /aprobaciones/{idSolicitud}`. Para
   `codigoTransaccion=CON-CORTE-E201`, el `idObjetivo` identifica el plan.
   Un contador con permiso de aprobación puede pedir
   `GET /contabilidad/cortes-e201/{id_plan}` para mostrar el manifiesto completo.
   `contenido` es texto JSON congelado y `hashPlan` es su SHA-256 calculado
   sobre la representación UTF-16LE de SQL Server. Mostrar los controles,
   la conciliación, los datos del asiento y la huella. Para enviar la decisión,
   conservar el hash devuelto por el servidor.
3. Usar `POST /aprobaciones/{idSolicitud}/aprobar` con `hashPlan` y
   `comentario` obligatorio de hasta 300 caracteres. Usar los indicadores
   `puedeAprobar`, `puedeRechazar` y `puedeCancelar` de la bandeja. Rechazo
   y cancelación usan las rutas habituales de E0-08. Retirar las llamadas
   al endpoint histórico `/contabilidad/cortes-e201/{id_plan}/aprobaciones`.
4. Un corte exitoso devuelve `Ejecutada`. Si el backend devuelve
   `APROBACION_PENDIENTE_RECUPERACION` (503), consultar la misma solicitud.
   `Aprobada` indica una decisión registrada con ejecución o cierre en
   recuperación. `Fallida` indica un cierre confirmado sin efecto. Leer
   `codigoError` y el historial para mostrar la causa.
5. Usar `GET /aprobaciones?bandeja=aprobadas` para encontrar cortes aprobados
   cuya aplicación o cierre sigue pendiente. Un contador autorizado, distinto
   del preparador, puede enviar
   `POST /aprobaciones/{idSolicitud}/revocar` con `comentario` obligatorio
   mientras el corte siga `Aprobada` y el backend pueda verificar que no
   produjo efecto. Al ganar la revocación, la solicitud queda `Fallida` con
   `codigoError=CORTE_REVOCADO`. Si la ejecución ganó el bloqueo, presentar
   el estado de la solicitud y su historial.

## Migraciones e identidad SQL

### Orden de aplicación

Ambos scripts verifican `SESSION_CONTEXT('migration_database')` contra el
nombre de la base conectada. El ejecutor E0-01 establece ese valor en cada base.

1. Detener el uso del circuito de corte durante la actualización. Verificar los
   prerrequisitos en cada base. En CooperativaDB, deben estar instalados E2-01
   (`001`, `004`, `006`, `007`, `008`) y
   `202611180802_aprobaciones_entrega.up.sql` de E0-08. La bandeja de E0-08
   debe existir antes de instalar el script histórico `007`. En SeguridadDB,
   deben estar instalados el catálogo, las solicitudes y la auditoría de E0-08,
   así como `202611292201_e201_auditoria_transaccional.up.sql` para el evento de
   ejecución.
2. Aplicar **primero en CooperativaDB**
   `migrations/cooperativa/202612181100_e201_cola_central.up.sql`. Confirmar
   `E201.ConsumoE008`, `E201.usp_ConsumirE008` y `E201.usp_ComprobanteE008`
   antes de continuar. Si la base carece del esquema E2-01, el script omite
   estos objetos. Esa instalación requiere sus prerrequisitos y la aplicación
   de este script antes de habilitar la operación en SeguridadDB.
3. Aplicar **después en SeguridadDB**
   `migrations/seguridad/202612181100_e201_cola_central.up.sql`. Verificar
   `CON-CORTE-E201` con estado `A` en `Seguridad.TransaccionesInterfaz`.
   El catálogo queda activo después de que exista el ejecutor en CooperativaDB.
4. Aplicar en CooperativaDB `202612181200_e201_preparacion.up.sql` para
   instalar la consulta de preparación bajo el principal privado.
5. Aplicar en CooperativaDB `202612181210_e201_calculos_preparacion.up.sql`.
   Esta actualización usa el capital vigente de E3-05 para seleccionar los
   subproductos de `21013505` y `21013510` y consulta el efectivo de las
   jornadas abiertas. Las líneas históricas sin una transacción y cuenta
   vinculadas a esos auxiliares quedan sin mapeo y bloquean la preparación.
6. Habilitar el backend actualizado. Para retirar la integración, detener el
   tráfico del corte y resolver las solicitudes en curso. En CooperativaDB,
   revertir primero `202612181210_e201_calculos_preparacion` y después
   `202612181200_e201_preparacion`. Revertir la cola central en SeguridadDB y
   finalmente en CooperativaDB.

### Principal y evidencia

- Mantener temporalmente el principal SQL dedicado existente y sus dos
  parámetros de conexión, `E201_SERVICIO_SQL_USER` y
  `E201_SERVICIO_SQL_PASSWORD`. CooperativaDB recibe la decisión que el backend
  comprobó en SeguridadDB y WorkOS. Conceder el procedimiento consumidor al
  principal general permitiría que sus otras conexiones suministraran una
  decisión directamente. Mantener únicamente el principal dedicado en
  `E201_ServicioWorkOS`, fuera de los roles de administración y escritura general.
  La comprobación de membresía SQL complementa la autorización institucional.
- Las autorizaciones, los recibos y `E201.PermisoWorkOS` anteriores quedan
  conservados como evidencia. Las entradas históricas quedan inoperantes,
  incluidos los recibos autorizados que se encuentren sin ejecutar al migrar.

## Consistencia y recuperación

La preparación y su evento de auditoría se confirman juntos en CooperativaDB.
E0-08 registra la solicitud, congela su resumen y conserva su propia huella. Un
fallo entre ambas confirmaciones se recupera reenviando la preparación idéntica.

Antes de aplicar, el backend revalida identidad, roles y permisos de ambas
personas. El bloqueo de E0-08 serializa ejecución, revocación y conciliación. En
CooperativaDB, el procedimiento vuelve a verificar manifiesto y versión del
objetivo bajo bloqueo. El movimiento contable, el recibo enlazado al identificador
central, el comprobante y el evento de ejecución comparten una transacción.

`APR_RECUPERACION` reintenta una aprobación ya registrada dentro de los límites
de E0-08. Si el corte ya se confirmó, el comprobante permite cerrar la solicitud
sin volver a contabilizar. `APR_AUD_RELEVO` entrega la auditoría pendiente a
la bitácora institucional con deduplicación por identificador de evento.
