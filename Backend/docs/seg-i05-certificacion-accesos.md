# SEG-I05 · Campañas de certificación de accesos

Este incremento incorpora el alta manual de campañas para personal, la asignación de jefaturas y la confirmación con evidencia. La pantalla queda pendiente. [Historia #1072](https://github.com/hugo-chicaiza/Banking-Platform/issues/1072), [backend #1073](https://github.com/hugo-chicaiza/Banking-Platform/issues/1073), [frontend #1074](https://github.com/hugo-chicaiza/Banking-Platform/issues/1074).

## Asignación de jefaturas

| Persona a revisar | Jefatura que se propone al crear la campaña |
| --- | --- |
| Personal de sucursal | Un supervisor activo con asignación vigente a la agencia principal del personal. El supervisor puede cubrir varias agencias. |
| Supervisor de sucursal o personal de Matriz | Un supervisor activo con agencia principal en Matriz. |
| Varios candidatos, ninguno o el único candidato es la propia persona | El administrador debe indicar un responsable explícito de la misma cooperativa. |

El administrador puede indicar un responsable distinto de la persona revisada al crear la campaña. Omitir `responsableId` solicita la asignación automática. El responsable se fija al abrir la campaña. Para un cambio posterior de jefatura queda pendiente la reasignación de revisiones abiertas.

## Contrato HTTP

| Método y ruta bajo `/api/v1/seguridad/certificaciones` | Resultado |
| --- | --- |
| `POST /campanas` | `ADMIN` abre una campaña y recibe `idCampana` y `totalAccesos`. Se registra una revisión por persona y rol. |
| `GET /campanas/{id_campana}/accesos` | El responsable ve exclusivamente sus asignaciones en la cooperativa de la sesión. Obtiene el nombre, rol a certificar, agencias, último acceso, plazo y evidencia disponible. |
| `PUT /campanas/{id_campana}/accesos/{id_acceso}/confirmacion` | El responsable confirma con un `comentario` de 1 a 500 caracteres. Se registran el actor y la hora UTC. |

El alta recibe `periodoDesde`, `periodoHasta`, `venceUtc` y `personas`. Cada persona incluye `usuarioId` y, para asignación explícita, `responsableId`. Si falta una jefatura inequívoca, devuelve `CERTIFICACION_RESPONSABLE_REQUERIDO`. Solo se admite una campaña abierta por cooperativa y rango de fechas.

La confirmación comprueba que el plazo siga vigente y que la persona conserve el rol. Repetir la misma confirmación por el mismo actor devuelve la evidencia original. La campaña se cierra al decidir el último acceso. La escritura de evidencia en Bitácora comparte la transacción con la decisión.

## Migración y verificación en QA

1. Confirmar que la instancia sea la de QA y que `SeguridadDB` tenga el organigrama y la política activa `Aislamiento.Entidad_Seguridad`.
2. Aplicar [la migración de SEG-I05](../migrations/seguridad/202612291210_seg_i05_certificacion.up.sql) con el procedimiento del entorno. La migración verifica el contexto de destino y crea las dos tablas con `IdEntidad` y aislamiento por filas.
3. Habilitar `CERTIFICACION_ACCESOS_ACTIVA=true` en el backend de QA después de migrar. Su valor inicial es `false`. La [reversión](../migrations/seguridad/202612291210_seg_i05_certificacion.down.sql) se detiene si encuentra campañas.
4. Desde el directorio `Backend`, ejecutar la prueba de SQL Server con la instancia privada de LocalDB `BankSegQa`. Crea una base nueva con dos cooperativas y datos ficticios.

```sh
python -m pytest tests/integration/seg_i05_sql_lab.py
python -m pytest tests/unit/test_autorizacion.py tests/unit/test_inventario_rutas.py -k "certificaciones or tabla_de_roles or inventario"
python -m pytest tests/unit/test_fuga_api_entre_entidades.py tests/unit/test_certificacion_jefaturas.py
```

La prueba en LocalDB cubre el filtro entre responsables y cooperativas, supervisión multiagencia, asignación a Matriz, casos manuales, cambio de rol, reintento y reversión de la decisión ante fallo de auditoría. Usa un procedimiento escritor de laboratorio. La validación de aceptación desde la interfaz sigue pendiente.

## Pendientes para completar la historia

- Aplicar el retiro efectivo del acceso y registrar la evidencia. Es el criterio de aceptación de #1072 y #1073.
- Generar campañas periódicas y ante cambios de funciones. Incluir alertas de vencimiento y reasignación cuando cambie la jefatura.
- Incorporar terceros, cuentas de aplicación y de sistema, y la revisión de privilegios mínimos. Las cuentas técnicas requieren un responsable designado.
- Completar #1074 y probar desde el navegador una campaña de tres accesos con dos confirmaciones y un retiro efectivo.
- Completar la evidencia de las casillas de estándares de las tres issues. Los resultados de este incremento cubren una parte de los controles descritos.
