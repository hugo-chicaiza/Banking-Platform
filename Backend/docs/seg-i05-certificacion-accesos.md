# SEG-I05 · Campañas de certificación de accesos

Este incremento incorpora el alta manual de campañas para personal, la asignación de jefaturas y las decisiones de confirmar o retirar con evidencia. [Historia #1072](https://github.com/hugo-chicaiza/Banking-Platform/issues/1072), [backend #1073](https://github.com/hugo-chicaiza/Banking-Platform/issues/1073), [frontend #1074](https://github.com/hugo-chicaiza/Banking-Platform/issues/1074).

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
| `GET /campanas` | El responsable lista sus campañas con el plazo, el período y el avance de sus asignaciones. |
| `GET /campanas/{id_campana}/accesos` | El responsable ve exclusivamente sus asignaciones en la cooperativa de la sesión. Obtiene el nombre, rol a certificar, agencias, último acceso, plazo y evidencia disponible. |
| `PUT /campanas/{id_campana}/accesos/{id_acceso}/confirmacion` | El responsable confirma con un `comentario` de 1 a 500 caracteres. Se registran el actor y la hora UTC. |
| `PUT /campanas/{id_campana}/accesos/{id_acceso}/retiro` | El responsable retira el rol en WorkOS y en el directorio local, revoca las sesiones de la cooperativa y deja evidencia con el mismo contrato de comentario. |

El alta recibe `periodoDesde`, `periodoHasta`, `venceUtc` y `personas`. Cada persona incluye `usuarioId` y, para asignación explícita, `responsableId`. Si falta una jefatura inequívoca, devuelve `CERTIFICACION_RESPONSABLE_REQUERIDO`. Solo se admite una campaña abierta por cooperativa y rango de fechas.

La decisión comprueba que el plazo siga vigente y que la persona conserve el rol. Repetir la misma decisión por el mismo actor devuelve la evidencia original. La campaña se cierra al decidir el último acceso. La escritura de evidencia en Bitácora comparte la transacción con la decisión y con la actualización local del acceso.

El retiro conserva los demás roles. Si se retira el único rol, se borra la membresía de esa cooperativa y el usuario local queda inactivo. El retiro respeta las protecciones del último administrador, cambios de rol en conciliación, jornadas abiertas y políticas de roles vigentes. Si falla el registro local, se intenta compensar el cambio de roles en WorkOS. Una sesión ya revocada requiere ingresar de nuevo.

## Migración y verificación en QA

1. Confirmar que la instancia sea la de QA y que `SeguridadDB` tenga el organigrama y la política activa `Aislamiento.Entidad_Seguridad`.
2. Aplicar [la migración de SEG-I05](../migrations/seguridad/202612291210_seg_i05_certificacion.up.sql) con el procedimiento del entorno. La migración verifica el contexto de destino y crea las dos tablas con `IdEntidad` y aislamiento por filas.
3. Abrir **Certificación de accesos** con ambos PR desplegados. El backend habilita las operaciones cuando encuentra las dos tablas de SEG-I05 en la base que usa. Mientras falte el esquema, responde `CERTIFICACION_NO_DISPONIBLE`. La [reversión](../migrations/seguridad/202612291210_seg_i05_certificacion.down.sql) se detiene si encuentra campañas.
4. Desde el directorio `Backend`, ejecutar la prueba de SQL Server con la instancia privada de LocalDB `BankSegQa`. Crea una base nueva con dos cooperativas y datos ficticios.

```sh
python -m pytest tests/integration/seg_i05_sql_lab.py
python -m pytest tests/unit/test_autorizacion.py tests/unit/test_inventario_rutas.py -k "certificaciones or tabla_de_roles or inventario"
python -m pytest tests/unit/test_fuga_api_entre_entidades.py tests/unit/test_certificacion_jefaturas.py
```

La prueba en LocalDB cubre el filtro entre responsables y cooperativas, supervisión multiagencia, asignación a Matriz, casos manuales, dos confirmaciones y el retiro efectivo del rol local. Comprueba el cierre en 3 de 3, el reintento y la reversión de la decisión ante fallo de auditoría. Usa un procedimiento escritor de laboratorio y un doble de WorkOS.

### Recorrido desde el navegador

1. Con `ADMIN`, abre **Accesos y roles → Certificación de accesos** en QA y crea una campaña con tres personas ficticias de la misma sucursal. Para este caso, usa un rol por persona y una jefatura distinta de los tres usuarios.
2. Abre una segunda sesión como la tercera persona y comprueba que puede usar una función que requiere el rol que se retirará.
3. En la sesión de la jefatura, abre la campaña, confirma los dos primeros accesos y retira el tercero. Cada decisión requiere un comentario.
4. Recarga la campaña y verifica **3 de 3 revisados**, estado **Cerrada** y quién tomó cada decisión. En la sesión de la tercera persona, vuelve a intentar la misma función y comprueba la pérdida de acceso. Guarda ambos resultados como evidencia.

La prueba de Chrome con datos simulados cubre la pantalla y las solicitudes. La aceptación integrada requiere una cooperativa de QA con WorkOS y la migración aplicada.

## Pendientes para completar la historia

- Generar campañas periódicas y ante cambios de funciones. Incluir alertas de vencimiento y reasignación cuando cambie la jefatura.
- Incorporar terceros, cuentas de aplicación y de sistema, y la revisión de privilegios mínimos. Las cuentas técnicas requieren un responsable designado.
- Completar la verificación integrada de #1074 en QA con un tenant de WorkOS.
- Completar la evidencia de las casillas de estándares de las tres issues. Los resultados de este incremento cubren una parte de los controles descritos.
