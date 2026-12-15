# Activación de E1-04

**AC4 y DSO-038 quedan pendientes de activación institucional.** `E104_POLITICA_ROLES_ACTIVA` tiene valor predeterminado `false`. Las altas y los cambios de roles se ejecutan por la ruta directa con los permisos y controles vigentes. Se suspenden la jerarquía configurable, las incompatibilidades institucionales y la aprobación adicional. Una política en preparación o un permiso de aprobación configurado por sí solo no activan esos controles.

Tras la aprobación institucional, verificar `E104_POLITICA_ROLES` mediante `app.modules.auth.politica_roles.vigente()`. El JSON declara `niveles`, `privilegiados` e `incompatibles` conforme al catálogo de roles del backend. Una vez verificada la configuración y preparada la cola, habilitar `E104_POLITICA_ROLES_ACTIVA=true`. En ese modo, una política ausente o inválida vuelve a rechazar las altas y las sustituciones efectivas de roles.

Para habilitar la cola, aplique `202611240900_e104_roles_aprobacion.up.sql` mediante la conexión de migración de SeguridadDB. El contexto de sesión `migration_database` confirma el destino y `e104_permiso_aprobar_roles` recibe el permiso institucional global. Configure el mismo valor en `E104_PERMISO_APROBAR_ROLES`. El solicitante debe tener administración institucional vigente. El aprobador debe ser otra persona, distinta también del usuario objetivo, con el permiso efectivo. El cliente de roles debe aceptar `202` con una solicitud pendiente.

Para habilitar el diario de correo, aplique `202611240901_e104_recuperacion_correo.up.sql` en SeguridadDB, confirme que `APR_RECUPERACION` se ejecuta y habilite `E104_RECUPERAR_CORREO`. El flujo cubre el correo de una cuenta ya vinculada. En ese modo el correo se envía en una solicitud separada. La cola recupera el resultado tomando como destino el correo confirmado en SQL y comprobando la respuesta vigente de WorkOS.

Antes de habilitar el diario, aplique también `202611240902_e104_conciliacion_roles_invitacion.up.sql`. La misma tarea recupera roles directos de membresías ya vinculadas. Si una edición deja una invitación en estado ambiguo, conserva el trabajo pendiente y suspende el vínculo hasta verificar la invitación. Consulte el [contrato de frontend](e104-contrato-frontend.md).

Mientras la política está suspendida, se pausa la ejecución de solicitudes institucionales de roles. Se conservan el diario de conciliación y la protección de usuarios con un cambio aprobado en recuperación cuando sus opciones correspondientes están configuradas. Revisar cualquier solicitud `Aprobada` con su evidencia SQL y el estado de WorkOS antes de reanudar la cola o retirar esas opciones.

## Asignación de cajeros

E1-04 es la única fuente de la asignación de cajeros. No hay opciones de transición: `E104_VERIFICAR_ASIGNACION_CAJA` y `E104_CORTE_ASIGNACION_CAJA` se retiraron y ya no se leen.

- **Apertura de caja (CAJ-03).** La agencia de la caja debe coincidir con la agencia principal vigente del cajero (`agencias_repository.principal_institucional`). Siguen vigentes el estado `Activo`, el vínculo con WorkOS y el rol `CAJERO` de `proteger_apertura_caja`. Sin agencia principal vigente, o con otra agencia, responde `409 CAJERO_NO_ASIGNADO_A_AGENCIA`. Si la agencia de la caja no está activa, responde `409 AGENCIA_NO_ACTIVA`, aunque la asignación siga vigente.
- **Regla única.** Es la misma del alcance de sesión, de `asignaciones` y de los autorizadores de dotación. Valen las filas activas de `Organizacion.UsuarioAgencia`. Solo un usuario que nunca tuvo filas E1-04 conserva su `AgenciaID`. Revocar o desactivar deja la fila con `Activo = 0`, así que el respaldo por `AgenciaID` no elude una revocación. La agencia principal solo es vigente si su fila está activa.
- **Altas, traslados y cambios de rol.** AUT-06, AUT-08, AUT-09 y la aprobación de roles toman siempre el bloqueo `E104_CORTE_ASIGNACIONES`, igual que la baja de agencias. Ninguno escribe en Caja. Quitar `CAJERO` ya no exige un corte pendiente.
- **Baja de agencias.** Cuenta los cajeros activos cuya agencia principal vigente es la agencia, incluidos los anteriores a E1-04.
- **`Caja.CajerosAsignadosAgencia`.** Se conserva con sus datos como historia. Ningún módulo la lee ni la escribe. Hay una prueba que lo comprueba.

No se requiere migración. Antes de desplegar, conviene revisar en solo lectura dos discrepancias: asignaciones históricas vigentes cuya agencia difiere de la principal de E1-04, y asignaciones históricas de usuarios que ya no tienen el rol `CAJERO`. El ensayo local `scripts/sql/e104/ensayo_asignaciones_caja.sql` sigue disponible para esa comparación. Revierte por defecto.
