# Hallazgo E0-08 · Rechazos definitivos en operaciones de aplicación diferida

**Estado:** resuelto en la rama `fix/e0-08-rechazo-definitivo-diferido`. La solución está descrita en [e008.md, «Fallos de aplicacion»](e008.md). Este documento conserva el diagnóstico original.

**Origen:** revisión del control de reverso de aportes con liquidación aprobada ([E7-10-control-reverso-aportes.md](E7-10-control-reverso-aportes.md)).

## Resumen

En las operaciones con `aplicar_diferido=True`, E0-08 trata **cualquier** `HTTPException` del objetivo como un fallo recuperable. Esto incluye los rechazos definitivos de negocio. La solicitud queda en `Aprobada`, se reintenta cada ciclo sin límite y no hay una vía administrativa para cerrarla.

## Comportamiento verificado en el código (antes de la corrección)

Las referencias son de `app/modules/aprobaciones/servicio.py` en `develop` `f02df858`.

| Pregunta | Respuesta | Evidencia |
| --- | --- | --- |
| ¿Distingue errores transitorios de rechazos definitivos de negocio? | **No, en operaciones diferidas.** Cualquier `HTTPException` (403, 409, 422…) suma `Intentos`, guarda `CodigoError='APROBACION_PENDIENTE_RECUPERACION'` y devuelve 503. En las operaciones **no** diferidas, en cambio, un 400/401/403/404/409/422 deja la solicitud `Fallida`, con evento y auditoría `APR_SOLICITUD_RESUELTA`. | `ejecutar`, rama `except HTTPException` (`if operacion.aplicar_diferido:`) frente a la rama siguiente (`Estado='Fallida'`) |
| ¿Hay un estado terminal para una solicitud aprobada que ya no puede ejecutarse? | **No para las diferidas.** `Fallida` existe, pero la rama diferida nunca la asigna. | Mismo bloque |
| ¿Los reintentos automáticos tienen límite? | **No.** `APR_RECUPERACION` (`tareas.recuperar`) llama a `servicio.ejecutar` para cada solicitud `Aprobada` en cada ciclo (60 s). `Intentos` solo se incrementa; ninguna ruta lo compara con un máximo. | `aprobaciones/tareas.py`; búsqueda de `Intentos` en `app/` |
| ¿Hay una resolución administrativa con trazabilidad y auditoría? | **No.** `resolver` solo acepta `Rechazada`/`Cancelada` sobre una solicitud `Pendiente`, y `cancelar_sistema` también actúa solo sobre `Pendiente`. El router expone `aprobar`, `rechazar` y `cancelar`, todos para `Pendiente`. | `servicio.resolver`, `servicio.cancelar_sistema`, `aprobaciones/router.py` |

Hay dos efectos más:
- **Se pierde el motivo real.** Se guarda `APROBACION_PENDIENTE_RECUPERACION` en lugar del código del negocio (por ejemplo, `REVERSO_NO_SOPORTADO`). La solicitud no muestra por qué no se ejecuta.
- **El objetivo queda bloqueado.** `Aprobada` mantiene `EnCurso=1`, y el índice único `UX_SA_E008_EnCurso` impide crear otra solicitud para el mismo objetivo mientras la solicitud no se cierre (`SOLICITUD_YA_PENDIENTE`).

Discrepancia documental: `docs/e008.md` dice que «un rechazo permanente del objetivo deja Fallida». Eso solo es cierto para las operaciones no diferidas.

## Operaciones afectadas

| Operación | Historia | Ejemplos de rechazo definitivo en `aplicar` que hoy quedan en recuperación indefinida |
| --- | --- | --- |
| Reverso de transacción (`reversos.OPERACION`) | E7-08 | `409 REVERSO_NO_SOPORTADO` porque se aprobó una liquidación de aportes entre la solicitud y su aprobación; cambios de jornada, piezas o saldo |
| Aprobación monetaria de ventanilla (`aprobacion_monetaria.OPERACION`), incluidas las ramas `Aporte_Certificado` y `Redencion_Certificado` | E7-06 / E7-10 | `403 SIN_PERMISO` (cajero sin autorización), `409 CUENTA_DESTINO_INVALIDA`, y los rechazos de negocio de `aportar`, `pagar` u `operacion_ventanilla` |
| Cambio de roles (`aprobacion_roles`) | E1-04 | `409 POLITICA_ROLES_CAMBIO`, `409 USUARIO_NO_HABILITADO` y otros rechazos de vigencia |

Las operaciones no diferidas no tienen este problema.

## Caso concreto de E7-10

`reversos.preparar` ejecuta `_validar_reverso`. Si la liquidación ya está aprobada al pedir el reverso, la solicitud se rechaza de inmediato con `409`, de forma limpia. El estado indefinido solo aparece en la carrera:
1. Se solicita el reverso del aporte.
2. Se aprueba la liquidación `CTA-LIQUIDAR-APORTES`.
3. Se aprueba el reverso.

La integridad financiera **no** se ve afectada: cada reintento vuelve a evaluar el control bajo bloqueo y nunca aplica el reverso. Esto lo cubre `test_liquidacion_y_reverso_concurrentes_no_dejan_estados_incoherentes[liquidacion]`. El problema es operativo: la solicitud queda abierta para siempre, se reintenta cada minuto y bloquea nuevas solicitudes sobre esa transacción.

## Solución implementada

| Recomendación | Resultado |
| --- | --- |
| 1. Separar definitivos y transitorios | Los 400, 403, 404, 409 y 422 quedan `Fallida` solo si, bajo el bloqueo de la solicitud, no hay comprobante y la operación confirma que no tuvo efecto. `CONTENIDO_ALTERADO`, o una confirmación que falla, es un resultado incierto y nunca se cierra. Cada operación puede declarar sus códigos transitorios; E1-04 declara `USUARIO_EN_CONCILIACION` |
| 2. Conservar el motivo real | `CodigoError` guarda el código del negocio; el evento `Aprobada → Fallida` y `APR_SOLICITUD_RESUELTA` lo conservan sin datos sensibles |
| 3. Limitar los reintentos | Parámetro `APR_MAX_INTENTOS_RECUPERACION` (10 si falta). Al alcanzarlo, la recuperación solo concilia con un comprobante íntegro, y la ejecución de la tarea queda `Parcial` |
| 4. Resolución administrativa | `POST /aprobaciones/{id}/cerrar-fallida`: permiso de aprobar de la operación, comentario obligatorio, sin autoaprobación y con auditoría. Nunca cierra lo aplicado ni lo incierto |
| 5. Corregir `docs/e008.md` | Hecho |

En E7-10, la carrera entre la liquidación y el reverso ahora deja el reverso `Fallida` con `REVERSO_NO_SOPORTADO`, sin efectos contables. Lo cubre `test_liquidacion_y_reverso_concurrentes_no_dejan_estados_incoherentes[liquidacion]`.

Pruebas: `tests/unit/test_e008_rechazo_definitivo.py` y `tests/integration/test_e008_rechazo_definitivo_sql_local.py` (`E008_SQL_LOCAL=1`).
