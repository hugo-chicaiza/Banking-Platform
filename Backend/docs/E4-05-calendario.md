# E4-05 · Calendario y períodos

| Operación | Respuesta | Acceso |
| --- | --- | --- |
| `GET /api/v1/contabilidad/calendario/{anio}` | `CalendarioContableAnual` | `CON-CONSULTAR` |
| `GET /api/v1/contabilidad/periodos?anio=2028` | Doce `PeriodoContable`, en orden mensual | `CON-CONSULTAR` |
| `POST /api/v1/contabilidad/calendario/{anio}` | 201 `CalendarioContableGenerado` | `CON-CALENDARIO` |

El [contrato versionado](../contract/contabilidad.json) incorpora las tres operaciones. Los [ejemplos JSON](../contract/examples/e4-05) contienen datos ficticios. Las consultas de fecha existentes conservan su respuesta y `GET /fechas-contables/actual` resuelve el instante del servidor SQL con la zona de Ecuador continental. Al alcanzar el corte, la función busca desde el día siguiente y comprueba que exista cada fecha hasta el primer hábil. Los flujos que entregan un instante histórico explícito conservan esa opción.

## Alcance y permisos

- Todo el router HTTP de Contabilidad exige una agencia operativa activa de tipo Matriz, incluido ADMIN. La pertenencia a Matriz entre las agencias asignadas no sustituye la selección operativa de la sesión. ADMIN conserva su alcance institucional dentro del módulo, sujeto al permiso de la operación.
- CONTADOR conserva la sesión en matriz y sus operaciones. SUPERVISOR conserva el requisito de matriz y el acceso por agencia. El listado y detalle de asientos se limitan a su agencia operativa.
- El calendario anual, los períodos, el plan de cuentas, la importación del CUC, los mapeos por producto y las plantillas generales son institucionales. Las plantillas con agencia y las reglas por agencia conservan sus controles de alcance. El alcance institucional de estos datos mantiene el requisito de entrar desde Matriz.
- Generar el calendario exige la función protegida `contabilidad.calendario.generar` o el permiso WorkOS `con-calendario`, según el modo activo. Aplica a CONTADOR y ADMIN autorizados con Matriz operativa. SUPERVISOR puede consultar el calendario y sus períodos.
- El corte E2-01 también es institucional. ADMIN y CONTADOR deben presentar el permiso WorkOS de preparación o aprobación correspondiente. La identidad del aprobador, la separación de funciones y las validaciones SQL siguen siendo obligatorias. Las aprobaciones de plantillas y mapeos conservan el permiso existente, la revisión por otra persona y el alcance del expediente.
- El registro del backend define las asignaciones esperadas. En el modo WorkOS, el tenant debe reflejar `con-calendario` y los permisos existentes `con-reclasificacion-preparar` y `con-reclasificacion-aprobar` en los roles aprobados.

## Integración con E1-11

[#368](https://github.com/hugo-chicaiza/Banking-Platform/issues/368) está asignado a `julimun-sys`. El inventario de solo lectura identificó el catálogo `Contabilidad.Feriado` con `FechaDesde`, `FechaHasta`, `FechaOriginal`, `EsTrasladado`, alcance nacional o local y `IdCiudad`. La asociación de un día generado se lee por `FechaContable.IdFeriado`. En la base de la rama no hay un adaptador de E1-11 ni una fuente que certifique la cobertura y el alcance institucional del año siguiente.

El puerto `feriados_efectivos(conn, anio)` recibe la conexión del generador dentro de la transacción. E1-11 entrega un mapa de fechas efectivas a `IdFeriado` del catálogo existente, con una sola resolución por día y cobertura anual confirmada. El proveedor expande los rangos efectivos y aplica el alcance institucional acordado, incluidos los traslados. El valor `None` significa que falta configuración. Un mapa vacío significa que la fuente confirmó que no hay feriados aplicables. El adaptador usa el catálogo de E1-11 cuando está disponible. La generación exige además cobertura anual certificada.

La generación también exige exactamente un valor activo de `CON_HORA_CORTE` para cada fecha, con la vigencia de parámetros en intervalo semiabierto. Si falta cualquiera de las configuraciones, responde 409 `CONFIGURACION_CALENDARIO_FALTANTE` y revierte. Cada inserción de fecha, período y evento `CON_CALENDARIO_GENERADO` pertenece a la misma transacción. La auditoría transaccional incluye el identificador de correlación de la petición.

El aviso del siguiente año aparece en la consulta anual desde el 1 de noviembre si faltan días o períodos. La tarea diaria `CON_AVISO_CALENDARIO` emite el aviso en el registro operativo. La programación propuesta es 10:15 UTC, equivalente a 05:15 de Ecuador continental.

## Migraciones propuestas

- [CooperativaDB, subida](../migrations/cooperativa/202611301530_contabilidad_calendario_anual.up.sql) y [bajada](../migrations/cooperativa/202611301530_contabilidad_calendario_anual.down.sql). La base inicializa los días históricos en `ABIERTO`. La reversión preserva el historial si ya existe algún cierre.
- [SeguridadDB, subida](../migrations/seguridad/202611301530_contabilidad_calendario_anual.up.sql) y [bajada](../migrations/seguridad/202611301530_contabilidad_calendario_anual.down.sql). Registra el tipo de evento y la tarea. La reversión preserva el catálogo de auditoría y el historial de ejecuciones.

## Coordinación pendiente de E4-06

Propuesta para Julian en [#384](https://github.com/hugo-chicaiza/Banking-Platform/issues/384). E4-05 incorpora `EstadoDia`, `CerradoPor` y `FechaCierre` a `Contabilidad.FechaContable`. E4-06 debe confirmar el uso de `UPDLOCK, HOLDLOCK` por `IdFechaContable` en la misma transacción que comprueba el estado y escribe el cierre o registra el asiento, con el mismo orden de adquisición. La generación usa un bloqueo transaccional por año en un recurso separado, `Contabilidad.Calendario:{anio}`.

El recálculo por cambios de feriados queda pendiente del adaptador de E1-11 y del protocolo de E4-06 para días abiertos sin asientos. El cierre diario y los flujos de asientos manuales son responsabilidad de sus historias.

## Verificación local

La suite del backend registró 5.608 pruebas aprobadas y 518 omitidas, con 84,41 % de cobertura sobre un piso de 84 %. El laboratorio SQL Server probó ambas migraciones de subida en una base ficticia, las dos solicitudes concurrentes, 366 días y doce períodos, el traslado, el corte de siete decimales, los huecos y la reversión ante fallo de auditoría. Las bajadas quedan como propuestas para revisión.
