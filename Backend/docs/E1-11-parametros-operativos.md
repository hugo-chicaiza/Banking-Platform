# E1-11 · Feriados y límites operativos

Las rutas de Parámetros y los ejemplos están en el [OpenAPI versionado](../contract/parametros.json) y en [examples/e1-11](../contract/examples/e1-11). Los ejemplos son ficticios. El alta y la edición de límites devuelven 202 con la solicitud E0-08. Se usa PAR-EDITAR con el objetivo LimiteOperacion y el permiso de aprobación parametros:aprobar. La aplicación comprueba nuevamente versión y vigencia bajo bloqueo. Los cambios a reglas históricas se hacen mediante otra vigencia.

Los feriados nacionales son los registros sin ciudad. Los locales solo afectan es_habil para su ciudad. Un traslado tiene fecha original y motivo, y el calendario usa su intervalo efectivo. La anulación lógica y la auditoría forman parte de la misma transacción. Toda mutación de Parámetros E1-11 exige ADMIN y Matriz operativa activa.

## Configuración y dependencias

- E111_GRUPOS_WORKOS es un objeto JSON de roles canónicos verificados de WorkOS a GrupoID institucional positivo. La API acepta grupos presentes en ese mapeo, y Caja resuelve los grupos a partir de los roles autenticados. Los valores corresponden a la institución y requieren confirmación previa al uso de reglas específicas por grupo.
- Caja conserva el bloqueo existente de la cuenta durante la lectura de acumulados y el registro del movimiento. Los controles institucionales se aplican a depósitos y retiros de ventanilla. La cuantía que exige segunda persona bloquea el registro con SEGUNDA_APROBACION_REQUERIDA hasta conectar una aprobación monetaria vinculada a la operación. La aprobación de una regla de límites es una acción diferente.
- CoberturaFeriado distingue un año confirmado sin feriados de un año sin configuración. La migración no inventa certificaciones o feriados. Falta acordar quién confirma la cobertura y por qué flujo.
- La reconciliación de Contabilidad recibe el bloqueo por IdFechaContable desde el servicio que coordine todos los escritores de asientos y el cierre E4-06. Antes de habilitarla hay que acordar la propiedad de EstadoDia, el orden frente al bloqueo mensual y el protocolo de los productores de asientos. El servicio verifica día, período y ausencia de asientos bajo la transacción. En HTTP queda protegido con CALENDARIO_BLOQUEO_NO_COORDINADO para cambios nacionales con filas contables existentes. El callback se prueba SQL local con un esquema ficticio. El alta local no modifica el calendario institucional.
- El cambio de consumo del catálogo por la generación anual corresponde a la rama independiente de integración E4-05. El calendario publicado conserva la exigencia de Matriz.

## Migraciones

Los UP de CooperativaDB y SeguridadDB llevan el id 202611301630. Agregan los indicadores de anulación y extraordinario al catálogo existente, cobertura anual, la tabla de límites cuando falta y los tipos de evento. Los DOWN son no destructivos. Revertir la aplicación conserva fechas, límites, certificaciones y auditoría. Verificar columnas y restricciones antes de aplicar en cada entorno.
