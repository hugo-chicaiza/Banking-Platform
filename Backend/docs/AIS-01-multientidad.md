# AIS-01 · Multientidad

Diseño del aislamiento entre las cooperativas (entidades) que comparten la plataforma (AIS-I01.1).

## 1. Decisión

Las cooperativas comparten las mismas tablas. Cada fila propia de una entidad lleva la columna
`IdEntidad smallint NOT NULL`. CooperativaDB y SeguridadDB siguen siendo dos bases separadas, sin claves
foráneas entre sí, y cada una aplica su propio aislamiento.

| Aspecto | Elección | Motivo |
| --- | --- | --- |
| Separación | Tablas compartidas con `IdEntidad`, no una base por cooperativa | Un solo esquema que desplegar, migrar y respaldar; dar de alta una cooperativa no crea infraestructura |
| Tipo de la clave | `smallint` interno | Ocupa 2 bytes en filas e índices y no depende del proveedor de identidad ni del ambiente |
| Dónde se aplica | En la base, con políticas de seguridad por filas | No depende de que cada consulta recuerde filtrar |

## 2. Relación con el proveedor de identidad

El registro de entidades es `Organizacion.Entidad` de SeguridadDB. Guarda `IdEntidad`, el id de la
organización de WorkOS (`IdOrganizacionWorkOS`, único), el estado (`A` o `I`) y una `Referencia` que se
envía a WorkOS como `external_id`. El id de la organización no se repite en las tablas de negocio como
clave de aislamiento. CooperativaDB tiene además su propia `Organizacion.Entidad`, con el perfil de cada
cooperativa.

- La entidad sale de la organización de la sesión validada, nunca de un dato enviado por el cliente.
- La coincidencia es exacta y con una entidad activa. Si no la hay, la petición responde 403; si el
  registro no se puede leer y no hay copia en memoria, 503.
- Para la primera entidad vale `WORKOS_ORGANIZATION_ID` mientras el registro no tenga su organización.
- El registro se guarda en memoria 60 segundos; si la relectura falla se usa la copia anterior.
- El alta la hace un administrador de plataforma (`Seguridad.AdministradorPlataforma`, concedido solo por
  script; no es un rol de WorkOS). Primero se guarda la fila y después se crea la organización; si algo
  falla se reintenta sin duplicar.
- Activar una cooperativa adicional sigue bloqueado (`ACTIVACION_NO_DISPONIBLE`). Solo se permite con
  `ACTIVACION_ENTIDADES_HABILITADA=true`, `APP_ENV=development` (fuera de él la app no arranca) y bases
  locales `*_desechable`; en Azure no se puede (además, el motor SQL no puede ser Azure SQL ni
  Managed Instance). Única excepción: un desarrollo compartido cuyos dos servidores SQL estén
  nombrados en `ACTIVACION_ENTIDADES_SERVIDORES_DEV` (vacío por defecto); ahí no se piden motor local ni
  bases desechables, pero sí todo lo demás. Antes de activar, con la fila del registro bloqueada, se comprueba: organización en WorkOS,
  datos sembrados, un administrador `Invitado` o `Activo`, marca `multientidad_desechable`=1 y políticas
  de aislamiento encendidas en todas las tablas `Propia` de las dos bases, con un login sin exención que
  vea sus definiciones (`VIEW DEFINITION`). Si falta algo responde 409 `ACTIVACION_INCOMPLETA`.
  Activar solo después de que `inicializacion` responda con éxito: la invitación no se puede comprobar
  en la base. Una entidad nueva tiene únicamente los módulos base: para ver socios hay que contratarle
  `clientes` (y sus dependencias) con `PUT .../modulos`.
- Toda tabla `Propia` tiene decisión de siembra: se copia, va en `EXCLUIDAS` o en `SIN_SIEMBRA`
  (`app/modules/plataforma/semillas.py`); lo exige `scripts.revisar_filtro_entidad`.
- Si faltan las tablas de personalización (PAR-I07) o las de calendario y series de índices (PAR-I03),
  o no hay permiso sobre ellas, la siembra omite ese grupo, lo anota en el resumen y sigue; repetirla
  después de aplicar la migración lo completa.
- Los módulos contratados de cada entidad se guardan en `Organizacion.EntidadModulo`.

### Entidad y organización en aprobaciones e interbancarias

Las solicitudes de aprobación y los registros interbancarios guardan además `IdOrganizacion`, la
organización de WorkOS de la entidad. No sustituye a `IdEntidad`: sus tablas son propias y el aislamiento
lo decide la política de fila. La correspondencia la aplica el código:

- La organización del usuario debe ser la de la entidad en curso; si no, la operación responde 403.
- Las consultas filtran por la organización del usuario, de la solicitud o del trabajo.
- Antes de aplicar una aprobación diferida se vuelve a validar, contra la organización de la solicitud, a
  quien la pidió y a quien la resolvió.
- Las tareas de aprobaciones corren dentro de cada entidad con la organización registrada para ella.
- El procesamiento de trabajos interbancarios toma solo los de la organización indicada y, antes de
  publicar o cancelar una solicitud, revalida al autor de la intención contra esa organización, que debe
  ser la de la entidad en curso.

## 3. Tablas propias y comunes

Cada tabla declara su grupo en la propiedad extendida `multientidad`, en su migración.

| Grupo | Qué contiene | `IdEntidad` y política |
| --- | --- | --- |
| `Propia` | Datos de una cooperativa: usuarios, agencias, clientes, cuentas, créditos, transacciones, caja, bóveda, contabilidad | Sí |
| `Común` | Datos iguales para todas: países, ciudades, actividades económicas, denominaciones, instituciones financieras, feriados nacionales, series oficiales | No |
| `Técnica` | Infraestructura, por ejemplo la bitácora de migraciones | No |
| `Registro de entidades` | El registro y los módulos contratados | Sin política: se leen para resolver la entidad |
| `Decidir` | Grupo que `verificar_aislamiento` lista aparte | No |

La aplicación solo deja escribir las tablas `Común` a un administrador de plataforma
(`Seguridad.AdministradorPlataforma`), además del rol que ya pide cada ruta; la lectura no cambia:

- `/catalogos/administracion/{clave}` en los catálogos que se describen con `soloPlataforma`.
- `POST` y `PATCH /catalogos/tipos-documento` y `PATCH /contabilidad/tipos-asiento/{idTipoAsiento}`.
- `POST`, `PATCH` y `DELETE /parametros/feriados` de un feriado nacional, y
  `POST /parametros/series-indices` y sus valores en una serie oficial
  ([PAR-I03](PAR-I03-calendario-reglas-series.md)).
- La aprobación de `CAT-CANAL`, `CAT-DENOMINACION` y `CAT-EDITAR-DOCUMENTO`: quien resuelve también
  debe serlo. Como nadie aprueba lo propio, hacen falta dos administradores de plataforma en la misma
  entidad.

Las claves únicas y las claves foráneas entre tablas propias incluyen `IdEntidad`, de modo que una fila no
puede referenciar datos de otra entidad. Ese SQL lo genera `scripts/multientidad_fase3.py`. La numeración
y los bloqueos de aplicación (`sp_getapplock`) también se separan por entidad.

## 4. Mecanismo de filtro

### Contexto de sesión

`app/core/database/db.py` (`get_engine`) es el punto de acceso SQL de la aplicación y registra los eventos
de `app/core/database/entidad.py` (las demás aperturas figuran como excepciones en el control de revisión):

1. Al prestar una conexión del pool se fija `SESSION_CONTEXT('IdEntidad')` con la entidad de la petición o
   tarea.
2. Al devolverla se limpia. Si no se puede limpiar, la conexión se descarta.
3. No se usa `@read_only`, porque la conexión se reutiliza.

Fuera de una petición (tareas programadas, scripts) se recorre cada entidad activa dentro de
`en_entidad`. Sin entidad en curso se usa la única activa; si hay varias, el contexto queda vacío.

### Políticas de fila

`scripts/generar_aislamiento.py` lee el catálogo de cada base y genera una política por esquema, con
`SCHEMABINDING`, sobre todas las tablas propias:

- `FILTER` (`Aislamiento.fn_Filtro`): solo se ven las filas cuyo `IdEntidad` coincide con el contexto. Sin
  contexto no se ve ninguna.
- `BLOCK` (`Aislamiento.fn_Bloqueo`): rechaza escrituras sobre filas de otra entidad.

El filtro admite además un rol de solo lectura para respaldos; el bloqueo no tiene excepciones. El
generador entrega la creación de cada política y, por separado, su activación y desactivación. También
produce el rol de aplicación `multientidad_aplicacion`, sin `db_owner` y con permisos por objeto; la
asignación de usuarios a ese rol se administra fuera del repositorio.

Una tabla propia nueva declara su columna, su `DEFAULT`, su grupo y sus dos predicados en la misma
migración (modelo: `202612271200_caj_i06_atencion.up.sql`).

### DEFAULT por contexto

El `DEFAULT` de `IdEntidad` sale del contexto de sesión, así los `INSERT` no necesitan nombrar la columna.
En las tablas convertidas es `ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)`; con la política
activa, una inserción sin contexto la rechaza el predicado de bloqueo.

### Documentos fuera de SQL

Los documentos y los sobres de PIN guardan `idEntidad`, se consultan filtrando por ella y se cifran con una
clave derivada por entidad (HKDF-SHA256). La primera entidad conserva la lectura del formato anterior.

## 5. Despliegue y costos

Orden de una puesta en marcha:

1. Migraciones de estructura: registro, grupo de cada tabla e `IdEntidad`.
2. Código que resuelve la entidad y fija el contexto; `DEFAULT` por contexto.
3. Claves compuestas.
4. Políticas, su activación y rol de aplicación.

Con una política activa, lo que no fije el contexto no ve filas: por eso el código va antes que las
políticas y, al revertir, se desactivan las políticas primero. Los guiones manuales confirman la base
destino (`scripts/sql/multientidad/confirmar_base.sql`). Con más de una entidad activa, el ejecutor de
migraciones exige que cada pendiente declare `-- multientidad: una-vez` o `por-entidad`.

| Costo | Efecto |
| --- | --- |
| Infraestructura | Compartida; una entidad nueva suma datos y carga, no servidores ni bases |
| Almacenamiento | 2 bytes por fila propia, más la columna en claves e índices |
| Peticiones | Fijar y limpiar el contexto en cada préstamo del pool; predicado en cada consulta propia |
| Tareas y migraciones `por-entidad` | El tiempo crece con el número de entidades activas |
| Operación | Respaldo y restauración son por base: recuperar una sola entidad requiere extraer sus filas |

## 6. Riesgos y controles

| Riesgo de diseño | Control |
| --- | --- |
| Una conexión reutilizada conserva la entidad anterior | Se fija al prestar y se limpia al devolver |
| Código que abre su propia conexión | `revisar_filtro_entidad` señala en `app/` los usos de las aperturas de SQLAlchemy, pyodbc y aioodbc fuera de `get_engine` sin excepción justificada |
| Tabla nueva sin clasificar o sin política, o retiro posterior del aislamiento | El mismo control sobre lo que declaran las migraciones; verificadores sobre la base |
| Referencias entre datos de dos entidades | Claves foráneas compuestas con `IdEntidad` |
| Proceso sin usuario que no sabe su entidad | Recorre las entidades activas; con varias, sin entidad no ve filas |
| Cambios de una política o de sus permisos | Rol de aplicación sin `db_owner`, definido por el generador; `verificar_aislamiento` |
| Carga de una entidad que afecta a las demás | Recursos compartidos: se vigila la capacidad de las bases y de la aplicación |

## 7. Defensa en profundidad

1. **Sesión:** la entidad se deduce de la organización validada.
2. **Aplicación:** permisos por rol y módulos contratados por entidad.
3. **Conexión:** contexto de sesión por préstamo del pool.
4. **Base:** predicados de filtro y de bloqueo.
5. **Integridad:** claves compuestas por entidad.
6. **Privilegios:** rol de aplicación con permisos por objeto (sección 4).
7. **Archivos:** filtro por entidad y clave de cifrado derivada.
8. **Revisión:** controles automáticos sobre código y bases.

## 8. Control de flujos de información

| Flujo | Control |
| --- | --- |
| Cliente → API | La entidad sale de la sesión validada. Con `PROXY_EXIGIDO`, solo se atiende lo que llega por el Worker |
| API y tareas → bases | Contexto de entidad por préstamo del pool y políticas de fila |
| Registro de entidades | Se lee para resolver la entidad; lo cambia el administrador de plataforma |
| Alta de una entidad | Las semillas copian de una entidad plantilla catálogos, parámetros, plan de cuentas, agencia matriz y numeraciones; no socios, cuentas, tarjetas ni movimientos |
| Tareas programadas | Corren dentro de cada entidad activa; las de mantenimiento común corren una vez, en la principal |
| Respaldos | Lectura de todas las entidades mediante el rol de solo lectura |
| Documentos | Consulta por `idEntidad` y cifrado con clave por entidad |
| Análisis de archivos | A VirusTotal, si está configurado, solo viaja el hash del archivo |

## 9. Comprobación y monitoreo

Desde `Backend`:

| Comprobación | Cuándo | Qué revisa |
| --- | --- | --- |
| `python -m scripts.revisar_filtro_entidad` (también en `tests/unit`, que corre en CI) | En cada cambio | Aperturas de conexión en `app/` y el estado que declaran las migraciones, en orden; no usa bases |
| `python -m scripts.verificar_multientidad --claves` | Tras migrar | Grupo, columna, `DEFAULT` y claves en las bases; solo lectura |
| `python -m scripts.verificar_aislamiento` | Tras migrar o activar | Predicados de cada tabla propia y estado de las políticas; solo lectura |
| `python -m scripts.probar_fuga` | Antes de activar cambios de aislamiento | Intenta accesos cruzados en una copia desechable marcada; escribe en ella |
| `python -m scripts.datos_entidad exportar` / `importar` | Para extraer o restaurar una sola cooperativa | Tablas propias, perfil, módulos y documentos con conciliación; restaura solo en copias desechables marcadas, en una entidad sin datos o reemplazando los suyos |

En operación:

- Avisos en el log: registro de entidades ilegible (`entidad: sin leer el registro`), conexión descartada
  por no poder limpiarla (`entidad: conexión descartada`) y sesión de una organización sin entidad activa
  (`auth: sesion de organizacion sin entidad activa`).
- Auditoría: las altas y cambios de entidades y módulos quedan como eventos `PLATAFORMA_*`, y los accesos
  denegados como `ACCESO_DENEGADO`.
- Alertas: la tarea `AUD_EVALUAR_ALERTAS` evalúa las reglas de alerta sobre la bitácora; `AUD_RELEVO_ALERTA`
  avisa de eventos que tardan en llegar a ella y `SIS_TAREA_SIN_EJECUTAR` de tareas fuera de su ventana.

El control lee el texto de las migraciones `.up.sql` y de los guiones sueltos; las reversiones `.down.sql`
no cuentan. Señala las tablas nuevas sin grupo, columna, `DEFAULT` o predicados; las nuevas que no son
`Propia` sin motivo declarado; y las sentencias que retiran columna, `DEFAULT`, predicado o política sin
reponerlos. El estado de cada base lo comprueban los verificadores.

Las excepciones del control están en `scripts/revisar_filtro_entidad.py`, cada una con su motivo; una
excepción que ya no se usa hace fallar el control.
