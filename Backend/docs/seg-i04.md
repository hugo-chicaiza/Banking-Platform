# SEG-I04 · Preparación de publicación del backend

### #1069 · Consumo de eventos

El backend consulta `GET https://api.workos.com/events` en `SEG_INACTIVAR_PERSONAL`. Para QA, verificar primero la clave con lectura de Events, el cliente del entorno y la asociación exacta organización-entidad. Usar `WORKOS_EVENTOS_PERSONAL=true` solo en el entorno verificado. No configurar un webhook ni enviar intentos desde el navegador.

La tarea recorre hasta 30 páginas de 100 elementos en la ventana de 30 minutos. Relee con deduplicación por entidad y evento. Una ejecución parcial requiere revisar los conteos de `SEG_EVENTOS_PERSONAL` con la traza de tarea. Los límites de fecha usan UTC con sufijo `Z`. Las páginas siguientes envían solo el cursor, porque [Events API](https://workos.com/docs/reference/events/list) no admite `after` con `range_start`. No extrapolar el umbral a intentos sin atribución, interrupciones mayores que la ventana ni accesos anteriores al procesamiento.

Ante `TAREA_PARCIAL`, buscar en el log técnico con el Trace ID de la ejecución:

| Evento | Campo | Lectura |
| --- | --- | --- |
| `SEG_INACTIVAR_PERSONAL` | `errores_eventos`, `errores_revocaciones`, `errores_avisos` | Etapa que falló |
| `SEG_EVENTOS_PERSONAL` | `causa=WORKOS_HTTP_<estado>` | Respuesta de WorkOS. Con 401 revisar la clave y con 403 el permiso `events:read` |
| `SEG_EVENTOS_PERSONAL` | `causa=CONFIGURACION_INCOMPLETA` o `ENTIDAD_NO_COINCIDE` | Clave o cliente ausentes, o entidad distinta de la organización |
| `SEG_EVENTOS_PERSONAL` | `descartes=CLIENTE_AUSENTE:n` o `CLIENTE_DISTINTO:n` | Eventos sin `context.client_id` o de otro cliente. No se cuentan |
| `SEG_EVENTOS_PERSONAL` | `descartes=ORGANIZACION_NO_ACREDITADA:n` | Titular sin una membresía única y anterior al intento |

En QA, registrar hora UTC y contador inicial de una cuenta de prueba sin sesiones de terceros. Verificar que cada evento válido incrementa una sola vez, que el umbral aprobado bloquea, que una repetición no suma y que la otra entidad permanece intacta. Confirmar por separado la revocación, el aviso y la denegación del siguiente ingreso. No conservar JSON del proveedor en evidencias compartidas.

### #1069 · Tiempo hasta el bloqueo

Una cuenta bloqueada se rechaza en la petición siguiente a la confirmación en SQL: cada petición con sesión consulta estado, bloqueo, corte, baja, vigencia y desuso, sin caché. Lo que tarda es conocer los fallos, que ocurren en AuthKit.

| Momento | Quién lo detecta | Demora |
| --- | --- | --- |
| Bloqueo o inactivación desde Usuarios, baja aprobada | La misma transacción | Petición siguiente |
| El titular completa el ingreso con fallos sin procesar | El callback, antes de crear la cookie | La de publicación del evento en WorkOS |
| Fallos sin un ingreso posterior, con otra sesión abierta | `SEG_INACTIVAR_PERSONAL` | Hasta 60 s más lo que dure el ciclo completo de tareas |

El callback lee como máximo diez páginas de la ventana de 30 minutos, con 3 s por petición y 5 s en total (`LIMITE_INGRESO`), y solo abre SQL si hay fallos del titular. Si WorkOS no responde o se agota el límite decide con lo ya registrado y deja `SEG_EVENTOS_INGRESO` con su `causa`. Requiere `WORKOS_EVENTOS_PERSONAL=true`.

**Limitación por publicación tardía.** [Events API](https://workos.com/docs/reference/events/list) no documenta cuánto tarda en publicar un evento ni lo garantiza. Un fallo que aún no está publicado cuando el titular completa el ingreso no se puede contar en ese momento. El ingreso se acepta, fija `IngresoPersonalUTC` y la tarea registra después ese fallo como `Intento`, sin sumarlo ni bloquear, porque es anterior al ingreso. Un evento publicado más de 30 minutos después queda fuera de la ventana y no se registra. Medir en QA la diferencia entre `OrigenUTC` y `CreadoUTC` de `Seguridad.EventoPersonal`, que incluye la espera de la tarea. Una decisión síncrona exigiría evaluar [AuthKit Actions](https://workos.com/docs/authkit/actions).

**Límite total.** Los 5 s incluyen páginas, membresías y SQL. Al agotarse, la causa es `LIMITE_TOTAL_AGOTADO` y la consulta termina aparte. Si confirma un bloqueo antes de registrar el ingreso, el ingreso se rechaza. Lo que procese después es anterior a un ingreso correcto y queda como `Intento`, sin sumar, igual que en la publicación tardía. Un bloqueo ya registrado se aplica siempre, responda o no WorkOS. Vigilar la frecuencia de esa causa: si es habitual, los fallos recientes se están evaluando solo en la tarea. Hay ocho consultas simultáneas por proceso y la espera en cola también cuenta para el límite.

**Reintentos.** Cada evento cuenta una vez por entidad. La fila del titular se bloquea antes de buscar el evento y la clave de `EventoPersonal` es entidad y evento, así que la tarea y el ingreso pueden leer el mismo fallo a la vez. Una transacción revertida no deja conteo. Lo comprueba `test_reintentos_y_concurrencia_no_duplican_fallos`.

La organización de cada intento se resuelve una vez por proceso durante la ventana. Antes se repetía en cada pasada y entidad.

El planificador espera 60 s después de que terminan todas las tareas, así que el período crece con la más lenta. Para medirlo, en SeguridadDB y solo lectura, por entidad:

```sql
DECLARE @entidad smallint = 1; -- repetir por entidad activa
EXEC sys.sp_set_session_context N'IdEntidad', @entidad;
WITH e AS (
  SELECT Codigo, InicioUTC, DATEDIFF(second, InicioUTC, FinUTC) AS Duracion,
         DATEDIFF(second, LAG(InicioUTC) OVER (PARTITION BY Codigo ORDER BY InicioUTC), InicioUTC) AS Periodo
  FROM Sistema.TareaEjecucion
  WHERE IdEntidad = @entidad AND InicioUTC > DATEADD(hour, -24, SYSUTCDATETIME()))
SELECT Codigo, COUNT(*) AS Ejecuciones, AVG(Periodo) AS PeriodoMedio, MAX(Periodo) AS PeriodoMaximo,
       AVG(Duracion) AS DuracionMedia, MAX(Duracion) AS DuracionMaxima
FROM e GROUP BY Codigo ORDER BY MAX(Duracion) DESC;
```

En la bitácora, cada fallo de ingreso lleva la persona en `IdObjetivo` y `bloqueo` en `Cambios`, que es `true` en el intento que bloqueó.

### #1069 · Cierre de la sesión de AuthKit

AuthKit guarda su propia sesión en el navegador. El ingreso usa `max_age=0`, que vuelve a pedir credenciales pero [conserva el `sid`](https://workos.com/blog/step-up-authentication). El backend rechaza durante 24 h los `sid` cerrados, así que tras un cierre hay que terminar también la sesión de AuthKit. Esa comprobación no cambia.

| Situación | Backend | AuthKit |
| --- | --- | --- |
| `POST /auth/logout` con sesión válida | Antes de responder invalida el `sid` y encola su revocación, en una sola transacción. Si no puede, no confirma el cierre | La cierra el navegador en `logoutUrl`. Si no llega, `SEG_INACTIVAR_PERSONAL` la revoca |
| `POST /auth/logout` con sesión revocada, vencida o no validable | Lo mismo, con el `sid` leído de la cookie cifrada. Si SQL falla, lo revoca por API | `logoutUrl` |
| 401 o ingreso rechazado después de autenticar | Deja el `sid` en `__Host-cierre_sesion` | El siguiente `GET /auth/login` pasa una vez por el logout y vuelve a `/login` |

`__Host-cierre_sesion` está cifrada, es HttpOnly, no da acceso y caduca a las 24 h. Se usa una sola vez, así que no puede formar un bucle. Si AuthKit conservara la sesión, el ingreso se seguiría rechazando.

Verificar en QA con el tenant, porque las pruebas locales simulan AuthKit:

1. `{origen del frontend}/login` está entre las Sign-out redirects de WorkOS.
2. Salir e ingresar con otra cuenta en el mismo navegador, sin borrar cookies.
3. Repetir con la sesión revocada desde Usuarios, con la vencida por inactividad y con la revocada en el panel de WorkOS. WorkOS no documenta qué hace su logout con una sesión ya revocada.
4. Cerrar la pestaña antes de llegar a `logoutUrl` y comprobar que la sesión queda revocada en WorkOS y sin pendientes.

#### Sign-out URIs en WorkOS

Las verifica quien tenga acceso al panel, en el entorno que usa cada backend: Applications, la aplicación de `WORKOS_CLIENT_ID`, pestaña Redirects, sección [Sign-out URIs](https://workos.com/docs/authkit/sessions).

| Origen | Sign-out URI |
| --- | --- |
| `FRONTEND_URL` | `{FRONTEND_URL}/login`, exacta y marcada como predeterminada |
| Previews admitidas por `FRONTEND_ORIGIN_REGEX`, solo desarrollo | `https://*.{dominio de las previews}/login` |

El backend envía siempre `return_to={origen}/login`, con HTTPS, sin barra final y sin parámetros. Un comodín cubre un solo nivel de subdominio, no puede ser la predeterminada y no se admite sobre un sufijo público. WorkOS no documenta qué hace con un `return_to` no registrado. Si tras salir el navegador no vuelve a `/login`, revisar primero esta lista. La invalidación en el backend no depende de ella.

#### Invalidación inmediata y revocación diferida

Son dos cierres distintos. El primero impide usar la sesión en este sistema. El segundo la termina en el proveedor.

| | Invalidación en el backend | Revocación en WorkOS |
| --- | --- | --- |
| Cuándo | Antes de responder al logout. Todas las instancias la rechazan en la petición siguiente | Al pasar el navegador por `logoutUrl`. Si no llega, normalmente entre uno y dos minutos después |
| Dónde queda | `Seguridad.SesionInvalidada`, 24 h | `Seguridad.EventoPersonal` con `Revocar=1`, sin caducidad, hasta que WorkOS responde |
| Si falla SQL | Con sesión válida, 503 y el cierre no se confirma | No se encola. Con sesión no validable se intenta por API en el momento |
| Si falla WorkOS | No le afecta | Se reintenta en cada pasada |

Las dos filas se guardan en una sola transacción. Mientras la revocación está pendiente, la cookie anterior ya no da acceso, aunque WorkOS todavía muestre la sesión activa.

**Condiciones.** `SEG_INACTIVAR_PERSONAL` activa en la entidad y su organización de WorkOS registrada. La tarea espera 30 s para no adelantarse al navegador y procesa 100 por pasada y entidad: primero los cortes de acceso de la última hora y el resto alternado, para que una revocación que falla siempre no bloquee a las demás.

**Limitaciones.** Una sesión sin registro en la entidad se revoca por API en el momento, sin reintento. Si SQL y WorkOS fallan a la vez no hay dónde guardar el pendiente y solo queda la salida del navegador. El registro técnico deja las dos causas.

**Sin migraciones.** Reutiliza `SesionInvalidada`, con el motivo `Logout` ya admitido, y las columnas `HuellaObjetivo`, `Revocar` y `Avisado` que creó `202612281002_seg_i04_acceso`.

El logout no lee `Organizacion.Usuarios`. Un cambio de estado retiene esa fila mientras invalida las mismas huellas por otra conexión (#2428), y esperarla con la huella tomada detendría los dos.

Pendientes por entidad, solo lectura:

```sql
DECLARE @entidad smallint = 1; -- repetir por entidad activa
EXEC sys.sp_set_session_context N'IdEntidad', @entidad;
SELECT Tipo, COUNT(*) AS Pendientes, MIN(CreadoUTC) AS MasAntiguo
FROM Seguridad.EventoPersonal WHERE IdEntidad = @entidad AND Revocar = 1 GROUP BY Tipo;
```

### #1070 · Autoría en la bitácora del Directorio

`SEG_DIRECTORIO` identifica a quien ejecuta. `Cambios` añade `solicitante` y `aprobador`, con su UsuarioID.

| Ejecución | Actor |
| --- | --- |
| `SEG_DIRECTORIO_PERSONAL` | Usuario `sys` |
| `POST /usuarios/directorio/sincronizar` | Quien la lanza |
| Baja, dentro de la aprobación | Quien aprueba |

Los fallos llevan el mismo actor y la referencia de la solicitud. Los registros anteriores no se modifican, porque la bitácora está encadenada: su autoría se consulta en `Seguridad.SolicitudAprobacion` con el número de solicitud.

## 1. Bloqueos y vigencias · #1069

La línea base ya aplicada comienza con `Backend/migrations/seguridad/202612281002_seg_i04_acceso.up.sql` en SeguridadDB. Requiere el esquema multientidad vigente, contexto migration_database confirmado, RLS activo en producción, sesiones E1-07 y catálogo de tareas. Confirmar FILTER y BLOCK en las tablas propias y las organizaciones activas. No cambiar las identidades SQL. Respaldar antes del corte y conservar cortes, eventos y revocaciones en cualquier reversión.

Mantener Hosted AuthKit y sus variables actuales WORKOS_API_KEY, WORKOS_CLIENT_ID, WORKOS_COOKIE_PASSWORD, WORKOS_REDIRECT_URI y WORKOS_ORGANIZATION_ID para la entidad principal. Para las demás entidades usar el registro de organizaciones. No se agrega otro desafío al login.

**Condiciones previas al despliegue**

- En modo ClientId, el backend resuelve el emisor de [AuthKit](https://workos.com/docs/authkit/sessions) por HTTPS en `https://api.workos.com/user_management/<clientId>/.well-known/openid-configuration`, sin redirecciones. Conserva el valor una hora por proceso y cliente. El SDK fija la URL de JWKS. El JWT recibido nunca elige el emisor ni las llaves. Para Legacy o modos alternativos definir `WORKOS_ISSUER` con el emisor verificado del entorno. Probar la salida HTTPS, el login y la renovación en QA. Si falla el descubrimiento sin caché válida, la aplicación devuelve 503.
- Verificar por entidad que no haya KeyUsuario duplicados y que RolesWorkOS concuerde con las membresías, también para invitados. Revisar UltimoAcceso o FechaCreacion antes de activar la tarea. La política deniega cuentas vencidas o sin uso desde la primera petición. La renovación no reinicia auth_time. Mantener los límites nativos de inactividad y duración iguales o inferiores a 15 minutos y 12 horas. El backend respeta límites locales más cortos.
- Ejecutar SEG_INACTIVAR_PERSONAL por entidad y mantener SES_CIERRE_VENCIDAS. La primera se registra activa cada minuto. UmbralPersonal admite 1 a 3, inicial 3. MinutosBloqueo admite desde 30 y DiasSinUso hasta 90. Al desbloquear se requiere autenticación nueva. Para sesiones sin actividad o con duración agotada se reintenta la revocación solo de la sesión invalidada. Probar con cuentas de control antes del despliegue.

### #1069 · K-ACC-01

Tras 2100 y 2101, con escrituras detenidas, ejecutar 202612291801 en CooperativaDB y 202612291802 y 202612291803 en SeguridadDB antes de actualizar la API. Verificar todas las entidades activas y revisar las inactivas antes de reactivarlas. Si quedan usuarios fuera de rango, el CHECK falla y se debe resolver su contexto sin desactivar RLS. Conservar evidencia previa de los valores aprobados y contrastar las solicitudes pendientes. Se reducen a tres solo los valores superiores vigentes o futuros y los umbrales personales superiores. No reiniciar contadores ni bloqueos. El próximo fallo se evalúa contra el nuevo límite.

El acuerdo de #1069 sustituye los límites iniciales de la issue. SEPS 2026-0157 art. 8.8 se evalúa para canales electrónicos según el ámbito del art. 2. La política interna se aplica al personal. ASVS 5.0 L3 6.1.1 y 6.3.1, PCI DSS 4.0.1 8.3.4 si aplica al entorno y LOPDP arts. 37 y 39 son referencias de revisión. La prueba local no acredita la recepción de eventos externos ni el cumplimiento integral. ISO/IEC 27001 e ISO 22301 requieren cotejo con copias autorizadas.

[Contrato OpenAPI](seg-i04.openapi.json). Laboratorio desechable desde Backend con `python -m pytest tests/integration/seg_i04_sql_lab.py`. Solo localhost, esquema mínimo con dos entidades, RLS activo, migraciones repetidas, verificadores de grupos, claves y predicados. No sustituye una prueba con el tenant ni una copia integral de las bases.

## 2. Directorio simulado · #1070

La migración ya aplicada `Backend/migrations/seguridad/202612281003_seg_i04_directorio.up.sql` sigue a 1002. Depende de sus vigencias, cortes de acceso, registro de sesiones y registro de revocaciones. No depende de la excepción MFA. Requiere la cola E0-08 y la política de roles E1-04 (parámetro SQL SEG_POLITICA_ROLES) con niveles, incompatibilidades y privilegios de la entidad. Confirmar la capacidad de invitar y administrar membresías en WorkOS. La tarea SEG_DIRECTORIO_PERSONAL se registra activa por entidad cada minuto.

Todas las rutas administrativas requieren ADMIN, sesión válida, origen permitido y usuarios.administrar si el editor de funciones está activo. Habilitar solo a los responsables los permisos siguientes.

| Operación | Permiso |
| --- | --- |
| POST /api/v1/usuarios/directorio/movimientos | seg:directorio:solicitar |
| Resolver SEG-DIRECTORIO en la cola | seg:directorio:aprobar |
| POST /api/v1/usuarios/directorio/sincronizar | seg:directorio:sincronizar |

Alta usa UsuarioCreate y su rol inicial. Cambio reemplaza la lista de roles y, si se envía, la vigencia; sin desde, hasta ni soporte la conserva. PUT /api/v1/usuarios/{idUsuario}/roles nunca escribe roles: crea la solicitud que corresponde (ver [contrato](seg-i04-frontend.md#cambio-de-roles)). Soporte exige desde y hasta con zona. Baja solo recibe accion y usuario. Una persona distinta aprueba. La baja corta el acceso en la misma transacción de aprobación y encola la revocación remota. Antes de aprobar revisar jornadas, solicitudes en curso y disponibilidad de otro administrador. Altas y cambios se sincronizan tras verificar el contenido, su versión, el comprobante y los permisos. El laboratorio SQL invoca el escritor E8-02 de develop y comprueba el hash, la solicitud y la acción Baja en Auditoria.vw_Bitacora. También ejecuta la sincronización y comprueba el rechazo 401 de la sesión anterior con la autenticación externa simulada.

### Revisión de autorización #1070

La función de administración cubre edición ordinaria y operaciones del directorio. No demuestra por sí sola autorización para iniciar altas, bajas ni sustitución de privilegios. Se conserva el permiso de solicitud. Se usa ADMIN global de la entidad para solicitar, decidir directamente y sincronizar manualmente. Se comprueban los vínculos internos al decidir y al procesar las decisiones. Los encargos de otras operaciones mantienen sus reglas. Una baja laboral impide reactivar mediante el editor administrativo.

Evidencia local en `test_directorio_personal.py`, `test_usuarios.py`, `test_fuga_api_entre_entidades.py` y `seg_i04_sql_lab.py`. Referencias K-ACC-70, K-ACC-75, K-TAR-37, K-REG-02 y K-REG-04. Verificar por separado en QA los permisos efectivos de la entidad y si hay movimientos históricos pendientes por encargo. Sin cambios en los privilegios del proveedor.

## Incremento local #1069

Sobre 1002 y 1003, sin repetirlas, aplicar en una ventana de mantenimiento con las tareas detenidas y el contexto de cada base verificado. Primero `cooperativa/202612282100_seg_i04_politicas.up.sql` y luego `seguridad/202612282101_seg_i04_identidad.up.sql`. Desplegar el backend después de ambas. Se conservan la política de sesiones E0-09, el historial de parámetros y los cortes de acceso. Para nuevas entidades la siembra excluye las políticas aprobadas en la plantilla y restablece el valor inicial de inactividad.

[Contrato de integración para frontend #1071](seg-i04-frontend.md). Comprobar en QA la asignación de `seg:personal:desbloquear` al administrador de seguridad y de `parametros:aprobar` al aprobador independiente. Sin el primer permiso se mantiene el vencimiento automático. La prueba de identidad usa el auth_time firmado del titular posterior al corte. No acredita por sí sola el tipo de factor. Se verifica la membresía actual del operador y se registra la referencia en la bitácora E8-02 en la misma transacción. No hay una segunda petición de MFA.

### Fallos observables y avisos

El acceso de personal deniega inmediatamente una cuenta bloqueada, fuera de vigencia o sin uso. El contador es transaccional y deduplica por entidad y evento. El corte local protege también durante un fallo de revocación remota. La tarea existente procesa las revocaciones pendientes.

- [Events de WorkOS](https://workos.com/docs/events) requiere lectura de eventos y de membresías por usuario. Consultar sin filtrar por organización. Si falta `data.organization_id`, comprobar una sola membresía activa del titular, sin otras filas ni páginas, creada y actualizada a más tardar al producirse el intento. Una consulta actual no reconstruye membresías eliminadas. Confirmar por separado la conservación del historial en WorkOS. Sin `user_id`, con datos contradictorios o ante ambigüedad, omitir la atribución. Confirmar el cliente de entorno, el registro de la entidad y la vinculación local exacta antes de contar.
- En QA partir de un titular activo con uno o dos fallos. Completar el acceso en AuthKit y el callback local. Comprobar cero intentos, ausencia de bloqueo, ingreso actualizado y sesión registrada. Releer la ventana y confirmar que un fallo anterior no vuelve a incrementar el contador. Un evento `authentication.mfa_succeeded` aislado, un callback rechazado o una renovación no restablecen el contador.
- Antes de conectar una fuente real, verificar que entrega esas claves por intento. Para Events API resolver primero la entidad, confirmar la transacción antes de avanzar el cursor y medir descartes sin datos personales. Una entrega por webhook firmado también necesita esas claves y deduplicación. Si faltan, hace falta una correlación de intento emitida y confirmada por el proveedor. Una acción posterior al éxito no observa cada error previo. [Radar](https://workos.com/docs/authkit/radar) aporta protección contra fuerza bruta, sin demostrar el umbral exacto por entidad. La activación se configura por entorno sin modificar AuthKit.
- SEG_EVENTOS_PROVEEDOR (#2185) lee de la misma API solo los cambios de factor o de clave y los accesos que Radar marca como riesgosos, los deja en la bitácora y los avisa a la persona. No lee los `*_failed`: comparte con `fallos_personal` la clave de EventoPersonal y un fallo guardado por otra vía dejaría de contar para el bloqueo. No cierra sesiones, porque estos eventos no traen organización. La persona se ubica por su user_id exacto en cada entidad. Aplicar `seguridad/202612301800_seg_eventos_proveedor.up.sql` antes del backend. La tarea nace inactiva y se puede ejecutar a mano en QA. Radar debe estar habilitado en el tenant.
- NOT #2284 se integró en 88df4157. Aplicar sus migraciones 202612281200 y 202612281202 antes de 2100 y 2101. Se conservan los eventos con Avisado=0 hasta confirmar el encolado. La tarea usa Aviso, encolar y despachar, con clave estable por entidad y evento. Avisado señala encolado durable. La entrega por canal independiente requiere evidencia de NOT. No se copian módulos del PR ni se crean colas paralelas.

### Trazabilidad de los criterios originales

Matriz de evidencia interna basada en #1069 y los issues SEG-L3. Los códigos K corresponden al catálogo normativo ecuatoriano del proyecto. No constituye certificación ni una revisión jurídica.

| Referencias | Control y evidencia | Alcance pendiente |
|---|---|---|
| ASVS 5.0 6.3.1 · PCI DSS 8.3.4 · PCI-CPL 6.4.b/c · K-ACC-01/02 y K-TAR-43 | seg_i04_sql_lab prueba tercer fallo, umbral dos por entidad, duración, evidencia posterior al corte y reversión sin auditoría. test_politicas_personal cubre límites y atribución | Eventos reales inequívocos y permiso operativo |
| ASVS 7.4.2/7.4.5 y 8.3.2 · K-ACC-36/47 · #2180 | Corte local, invalidación de sesiones, baja y revalidación del operador. test_sesion_requisitos y laboratorio SQL | Revalidación universal de permisos fuera del alcance de este flujo |
| ASVS 7.1.1, 7.3.1/2 y 8.2.4 · PCI DSS 8.2.8 · PCI-CPL 6.3.a · K-ACC-33/34/48 y K-TAR-40 · #2179 | Inactividad hasta 15 minutos, duración hasta 12 horas desde autenticación y validación por petición. test_cierre_por_actividad | Riesgo contextual general de SEG-L3 |
| ASVS 6.3.5/7 · K-ACC-16 | SEG_EVENTOS_PROVEEDOR y AUD_EVALUAR_ALERTAS. test_eventos_proveedor, test_avisos_personal y test_eventos_avisos_sql | Prueba con el tenant, activación de la tarea y entrega por canal real |
| PCI DSS 8.2.7 · K-TAR-39 | test_limites_de_politica_y_soporte y bitácora del directorio | Verificar vigilancia operativa del soporte |
| ASVS 8.4.2 y 7.5.3 · K-ACC-48 y K-TAR-119 · #2182 y #2186 | Operador distinto, autorización actual, autenticación reciente del titular, auditoría y sesión firmada | Evaluación del dispositivo y factor ligado a cada operación de la lista SEG-L3. #1068 sigue separado |

### #1070 · Evidencia parcial de control de cambios de acceso

Referencias de revisión para SEG-I04 y SEG-L3: ASVS 5.0 L3 (autorización y registro),
PCI DSS 4.0.1 (requisitos 7, 8 y 10 donde aplique), LOPDP (minimización y seguridad),
K-ACC-69, K-ACC-70, K-ACC-75, K-TAR-37, K-REG-02 y K-REG-04.

- `test_fotografia_de_directorio_y_version` y `test_cambio_concurrente_impide_sincronizar` cubren la foto y el cambio de versión con conexiones simuladas.
- `test_foto_no_cruza_entidad` verifica el filtro y la falta de coincidencia. No acredita por sí solo las políticas RLS desplegadas.
- `test_directorio_historico_no_aprobable_conserva_rechazo_cancelacion_y_traza` cubre la denegación por API y el Trace ID. `test_alta_persona_solo_en_detalle_para_decisor` comprueba el alcance de la identificación enmascarada.

No se acredita un cruce completo. Quedan pendientes las pruebas integradas de decisiones y aislamiento bajo RLS, la revisión de aplicabilidad sectorial ecuatoriana y la verificación con copia autorizada de las normas restringidas que correspondan, incluidas ISO 27001 e ISO 22301.
