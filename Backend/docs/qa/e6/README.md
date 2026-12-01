# Certificación QA de E6-01 y E6-06

Estado: preparado para ejecución. La certificación exige evidencia de un recorrido real en QA aislado. Referencia de backend: develop c9c6898.

## 1. Preparación y acceso

- El responsable de QA debe confirmar la URL, ambas bases aisladas, la organización WorkOS de QA y la posibilidad de restaurar o descartar las copias. Verificar también que el backend desplegado en QA contiene #611, #610 y #572, que el catálogo de auditoría contiene ambos códigos de E6-01 y que correo e integraciones externas apuntan a recursos QA.
- Acceso a sesiones QA independientes de ASESOR y SUPERVISOR, acceso de lectura en SSMS a las tablas consultadas, operador QA autorizado para ejecutar tareas y DBA de la copia desechable para el fallo controlado. El DBA necesita ALTER sobre la tabla de bandeja únicamente en esa copia.
- Los IDs internos 36 y 33 corresponden a la revisión anterior. En QA, cotejar el sujeto de /auth/me con el vínculo institucional según la consulta de prevalidación. Si el clon o WorkOS de QA usa otras identidades, registrar el mapeo y comprobar los mismos roles y permisos antes de ejecutar. No usar una sesión de otro ambiente.
- Tomar un snapshot inicial o disponer de bases desechables. No iniciar solicitudes mientras otra prueba pueda cambiar las cuentas del caso.

## 2. Datos sintéticos

| Referencia del caso | Datos que debe preparar el operador de fixtures QA |
|---|---|
| E6-01 apertura | Cliente natural adulto sintético, activo y habilitado, riesgo aprobado, expediente vigente y capacidad para una cuenta nueva. Agencia operativa 002 y subproducto activo que admita al titular. |
| E6-01 rollback y recuperación | Segundo cliente con las mismas condiciones o cupo disponible en el primero. Crear una cuenta pendiente separada, con saldo cero y apertura en la fecha de Ecuador. |
| E6-06 | Cliente natural sintético con cumpleaños en la fecha de Ecuador y año igual al actual menos el valor vigente de CLI_EDAD_MAYORIA. Usar fecha de registro anterior o igual al hito. Cuenta juvenil activa de 002 con tutor vigente y saldo de ejemplo de 125,00 proveniente de la fixture contable, saldo retenido cero y sin retenciones activas ni solicitudes concurrentes. |
| E6-06 destino | Subproducto adulto activo del mismo tipo, elegible para el titular, con auxiliar CAPITAL vigente y distinto del origen. Contabilidad QA confirma ambos IDs en la fecha contable de la prueba. |

Provisionar mediante las herramientas institucionales de fixtures o una copia QA aprobada. Usar un alias de corrida como QA-E6-001 en el registro de prueba y anotar los IDs generados en un archivo local sin versionar. No usar identificaciones, correos, nombres ni números de cuenta reales.

## 3. Orden de ejecución

1. [Inicio de sesión y solicitudes HTTP](http.md). Ejecutar la prevalidación con 36 y 33 antes de crear datos. [SQL de prevalidación](prevalidacion-seguridad.sql).
2. [E6-01](e6-01.md). Ejecutar apertura y anulación normal, validar correlación, luego rollback y recuperación en una cuenta separada.
3. [E6-06](e6-06.md). Tomar evidencia previa, ejecutar dos veces la tarea QA, consultar elegibilidad, solicitar, comprobar segregación, aprobar y verificar persistencia, contabilidad y auditoría.
4. Conservar las evidencias y realizar la limpieza.

## 4. Aprobación, rechazo y evidencias

| Caso | Aprueba si | Rechaza si |
|---|---|---|
| E6-01 normal | HTTP 201/200, PDF disponible, estado final Anulada y un evento entregado por cada Trace ID con el mismo IdEvento en origen y destino. | Hay cambio parcial, evento ausente o duplicado, o no se puede correlacionar. |
| E6-01 rollback y recuperación | El fallo no cambia la cuenta ni deja evento de éxito. Tras retirar el fallo, el reintento prospera. Un evento pendiente se entrega una vez aunque el relay se ejecute dos veces. | La anulación parcial sobrevive, el evento se pierde, o el relay duplica destinos. |
| E6-06 | Un hito, destino elegible, solicitud Ejecutada por un segundo usuario, tutor finalizado, número y saldo iguales, dos movimientos balanceados con los auxiliares esperados e historial trazable. La autoaprobación con ambos permisos se rechaza. | Falla un control, cambia el saldo o número, hay movimientos extra o falta trazabilidad. Si falta evidencia o un prerrequisito, registrar Pendiente. |

Conservar versión desplegada, hora Ecuador y UTC, alias de corrida, IDs internos de fixture, códigos HTTP y X-Request-Id, evidencias SQL antes y después, bitácora, historial de aprobación, ejecuciones de tareas y acta de limpieza. Para el PDF conservar estado, tipo de contenido y resultado visual. Excluir cookies, tokens, datos personales y número completo de cuenta de los adjuntos. Conservar los resultados brutos solo en el repositorio privado de evidencias autorizado.

## 5. Limpieza

1. Retirar el trigger QA aunque el caso falle, verificar su ausencia y restablecer el ciclo de relay de la instancia aislada. Cerrar sesiones QA.
2. Exportar la evidencia mínima y entregar los IDs al responsable de fixtures. Restaurar ambas copias desde el mismo checkpoint inicial o descartar ambas bases y reprovisionar. Eliminar los archivos temporales generados por el caso conforme a la política QA.
3. Verificar que la copia restaurada carece de cuentas, solicitudes y marcas de la corrida y que el backend apunta a la pareja de bases correcta. No borrar manualmente bitácoras, asientos ni historial de aprobaciones. Si las copias no se pueden restaurar o descartar, reservar otras copias antes de comenzar.
