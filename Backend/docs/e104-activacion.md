# Activación de E1-04

Aplicar 202612171200_e104_politica en CooperativaDB antes del backend. E0-09 administra SEG_POLITICA_ROLES como Texto sensible global (máximo 500 caracteres). Solicitar y aprobar en E0-08 un JSON compacto con activa (booleano), recuperar_correo (booleano), permiso (permiso global de aprobación existente) y politica (objeto con niveles, privilegiados e incompatibles). Sin valor vigente ambas funciones quedan apagadas. Una definición ausente o valor inválido impide la operación. No hay caché de proceso.

Antes del cambio trasladar mediante aprobación cualquier política en uso. No desplegar si una política activa queda sin su equivalente vigente. Verificar los permisos contra Seguridad.TransaccionesInterfaz y drenar solicitudes pendientes antes de desactivar o rotar el permiso. Las antiguas variables de política ya no se leen.

Para habilitar la cola, aplique `202611240900_e104_roles_aprobacion.up.sql` mediante la conexión de migración de SeguridadDB. El contexto de sesión `migration_database` confirma el destino y `e104_permiso_aprobar_roles` recibe el permiso institucional global. Configure el mismo valor en `permiso`. El solicitante debe tener administración institucional vigente. El aprobador debe ser otra persona, distinta también del usuario objetivo, con el permiso efectivo. El cliente de roles debe aceptar `202` con una solicitud pendiente.

Para habilitar el diario de correo, aplique `202611240901_e104_recuperacion_correo.up.sql` en SeguridadDB, confirme que `APR_RECUPERACION` se ejecuta y habilite `recuperar_correo`. El flujo cubre el correo de una cuenta ya vinculada. En ese modo el correo se envía en una solicitud separada. La cola recupera el resultado tomando como destino el correo confirmado en SQL y comprobando la respuesta vigente de WorkOS.

Antes de habilitar el diario, aplique también `202611240902_e104_conciliacion_roles_invitacion.up.sql`. La misma tarea recupera los roles directos de membresías ya vinculadas registrados antes de exigir aprobación en todo cambio; AUT-09 ya no crea trabajos nuevos. Si una edición deja una invitación en estado ambiguo, conserva el trabajo pendiente y suspende el vínculo hasta verificar la invitación. Consulte el [contrato de frontend](e104-contrato-frontend.md).

Mientras la política está suspendida, se pausa la ejecución de solicitudes institucionales de roles. Se conservan el diario de conciliación y la protección de usuarios con un cambio aprobado en recuperación cuando sus opciones correspondientes están configuradas. Revisar cualquier solicitud `Aprobada` con su evidencia SQL y el estado de WorkOS antes de reanudar la cola o retirar esas opciones.

## Cambio de comportamiento: todo cambio de roles requiere aprobación (#363, #1070)

| | Antes | Ahora |
|---|---|---|
| `PUT /usuarios/{idUsuario}/roles` (AUT-09), roles no privilegiados o retiradas | 200, se aplicaba en la petición | 202 con `idSolicitud`; se aplica tras la aprobación de otra persona, en la siguiente ejecución de `SEG_DIRECTORIO_PERSONAL` (cada minuto) o al sincronizar manualmente |
| Agregar un rol privilegiado con la política activa | 202, `SEG-USUARIO-ROLES` | Igual |
| Otorgar `ADMIN` | 202, `SEG-ADMIN-ROL` | Igual |
| Pedir los roles que ya tiene | 200 | Igual |
| `POST /usuarios` (AUT-06, #362) | Según su política de altas | Igual |

**Quién puede solicitar.** Los cambios que van por `SEG-DIRECTORIO` exigen `ADMIN` sin `CAJERO` ni `ASESOR` y `seg:directorio:solicitar`. Decide otro administrador con la misma condición y `seg:directorio:aprobar`. Otros roles adicionales, como `AUDITOR`, no lo impiden. Quien tenga `ADMIN` con `CAJERO` o `ASESOR`, o no tenga el permiso, recibe 403 en estos cambios. Conserva la solicitud de `ADMIN` y el bloqueo o la inactivación de usuarios.

**Revocación urgente.** Bloquear o inactivar con `PATCH /usuarios/{idUsuario}` no pasa por la cola: aplica al instante, cierra las sesiones y no exige los permisos del directorio, aunque haya una solicitud de roles pendiente. También invalida un cambio aprobado que aún no se haya aplicado. Retirar un rol a quien debe seguir activo sí espera la aprobación: si urge, bloquear primero. La baja laboral mantiene su aprobación. Si hay un movimiento de directorio pendiente de la misma persona, antes se cancela o se rechaza; mientras tanto, bloquear o inactivar.

**Antes de desplegar, por entidad:**

- Al menos dos administradores que cumplan la condición anterior, con `seg:directorio:solicitar` y `seg:directorio:aprobar`. Con uno solo nadie puede decidir.
- `SEG_POLITICA_ROLES` vigente. Sin ella, estos cambios responden 503 `POLITICA_ROLES_NO_CONFIGURADA`.
- `SEG_DIRECTORIO_PERSONAL` activa.
- Cliente que trate el 202 de `PUT /roles` como solicitud pendiente. Ver el [contrato](seg-i04-frontend.md#cambio-de-roles).

No requiere migración.

## Asignación de cajeros

E1-04 es la única fuente de la asignación de cajeros. No hay opciones de transición: `E104_VERIFICAR_ASIGNACION_CAJA` y `E104_CORTE_ASIGNACION_CAJA` se retiraron y ya no se leen.

- **Apertura de caja (CAJ-03).** La agencia de la caja debe coincidir con la agencia principal vigente del cajero (`agencias_repository.principal_institucional`). Siguen vigentes el estado `Activo`, el vínculo con WorkOS y el rol `CAJERO` de `proteger_apertura_caja`. Sin agencia principal vigente, o con otra agencia, responde `409 CAJERO_NO_ASIGNADO_A_AGENCIA`. Si la agencia de la caja no está activa, responde `409 AGENCIA_NO_ACTIVA`, aunque la asignación siga vigente.
- **Regla única.** Es la misma del alcance de sesión, de `asignaciones` y de los autorizadores de dotación. Valen las filas activas de `Organizacion.UsuarioAgencia`. Solo un usuario que nunca tuvo filas E1-04 conserva su `AgenciaID`. Revocar o desactivar deja la fila con `Activo = 0`, así que el respaldo por `AgenciaID` no elude una revocación. La agencia principal solo es vigente si su fila está activa.
- **Altas, traslados y cambios de rol.** AUT-06, AUT-08, AUT-09 y la aprobación de roles toman siempre el bloqueo `E104_CORTE_ASIGNACIONES`, igual que la baja de agencias. Ninguno escribe en Caja. Quitar `CAJERO` ya no exige un corte pendiente.
- **Baja de agencias.** Cuenta los cajeros activos cuya agencia principal vigente es la agencia, incluidos los anteriores a E1-04.
- **`Caja.CajerosAsignadosAgencia`.** Se conserva con sus datos como historia. Ningún módulo la lee ni la escribe. Hay una prueba que lo comprueba.

No se requiere migración. Antes de desplegar, conviene revisar en solo lectura dos discrepancias: asignaciones históricas vigentes cuya agencia difiere de la principal de E1-04, y asignaciones históricas de usuarios que ya no tienen el rol `CAJERO`. El ensayo local `scripts/sql/e104/ensayo_asignaciones_caja.sql` sigue disponible para esa comparación. Revierte por defecto.
