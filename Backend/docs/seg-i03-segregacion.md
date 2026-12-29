# SEG-I03 · Segregación de funciones por cooperativa

La política impide asignar a un perfil operativo dos funciones incompatibles, incluso si las obtiene de roles distintos. Este incremento incluye la base de políticas de #1062 y la validación de incompatibilidades de #1063. La historia completa se sigue en #1061.

## Cómo se aplica la política

- Cada cooperativa guarda sus pares en `Seguridad.PermisoIncompatible`. El backend obtiene la entidad de la sesión y SQL Server aplica también la política de aislamiento por filas. Cada par admite un único orden y se puede configurar de forma independiente por cooperativa.
- Los pares de este incremento usan identificadores del catálogo de funciones de la plataforma. La migración incluye un ejemplo de separar el registro y la autorización de una operación en las cooperativas activas. Las nuevas cooperativas configuran su política sin copiar la de una entidad plantilla.
- La validación combina los roles del usuario y verifica el acceso efectivo a cada función, con sus dependencias. Si el editor por funciones está activo, usa sus ajustes vigentes. Con el editor apagado, usa los roles iniciales del catálogo.
- Las altas, las asignaciones de roles y sus caminos de aprobación comprueban el perfil resultante antes de aplicarlo. Una edición de la matriz verifica los roles editados y las combinaciones de los usuarios activos de la cooperativa. Ambas escrituras se coordinan con el mismo bloqueo de cambios administrativos.
- Un conflicto nuevo devuelve HTTP 422 con `PERMISOS_INCOMPATIBLES` y los dos identificadores. La matriz permite retirar permisos para corregir conflictos preexistentes. Una política inaccesible o una función desconocida devuelven 503.
- El perfil `ADMIN` queda exento de esta restricción de asignación. Los flujos de negocio verifican por separado el actor, el alcance y las confirmaciones requeridas para cada etapa. Cuando un flujo exige una segunda persona, un administrador sigue sujeto a esa condición.

## Preparación y verificación en QA

1. Confirmar la instancia y la base `SeguridadDB` del entorno de QA. Deben existir `IdEntidad` en `Seguridad.AccesoFuncionRol` y `Seguridad.PestanaRol`, y la política `Aislamiento.Entidad_Seguridad` debe estar activa.
2. Aplicar [la migración de políticas](../migrations/seguridad/202612291200_seg_i03_politicas_acceso.up.sql) con el procedimiento de migración acordado para el entorno. El script verifica el destino con `SESSION_CONTEXT('migration_database')`. Crea también las tablas de horarios, permisos por campo y roles críticos para los tramos siguientes.
3. Habilitar `SEGREGACION_FUNCIONES_ACTIVA=true` en el backend de QA después de aplicar la migración. El valor inicial es `false`. Si el caso usa ajustes de la matriz en ejecución, comprobar también la configuración de `EDITOR_FUNCIONES_ACTIVO`.
4. Con perfiles ficticios, asignar por separado cada función de un par a dos roles. Intentar asignar ambos roles a la misma persona. El backend debe rechazar el cambio y conservar los roles anteriores.
5. Repetir desde la matriz con un usuario que ya tenga los dos roles. El guardado debe rechazar el permiso que introduce el conflicto. Retirar un permiso incompatible debe seguir siendo posible. Repetir el caso con una política diferente en una segunda cooperativa.
6. Registrar el resultado y la evidencia por cooperativa antes de ampliar la activación. La [reversión](../migrations/seguridad/202612291200_seg_i03_politicas_acceso.down.sql) se detiene si eliminaría reglas configuradas.

## Evidencia y trabajo pendiente

Las pruebas de asignación y edición comprueban que un conflicto impide la escritura y que el perfil de administración conserva el tratamiento acordado. En LocalDB se comprobaron la aplicación y reversión de la migración, la unicidad y el aislamiento entre dos cooperativas ficticias.

```sh
python -m pytest Backend/tests/unit/test_funciones_rol.py Backend/tests/unit/test_usuarios.py Backend/tests/unit/test_e104_cola_roles.py Backend/tests/unit/test_e104_aprobacion_roles.py Backend/tests/unit/test_directorio_personal.py Backend/tests/unit/test_boveda_solicitudes.py Backend/tests/unit/test_boveda_contabilidad.py Backend/tests/unit/test_caj07_asignada_a_mi.py
```

- #1062 y #1063 tienen evidencia parcial de segregación y aislamiento. Quedan por verificar los pares institucionales y por aplicar en servidor las políticas de horario y campo.
- #1064 abarca las firmas y los avisos cuando cambia un rol crítico. #1065 abarca el reporte de perfiles excesivos. #1066 abarca la edición y la validación funcional desde el frontend.
