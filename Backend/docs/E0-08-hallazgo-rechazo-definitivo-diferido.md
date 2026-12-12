# Hallazgo E0-08 · Rechazos definitivos en operaciones de aplicación diferida

**Estado:** abierto. Corresponde a E0-08 (motor de aprobaciones) y a su responsable. Desde E7-10 no se modificó E0-08: este documento solo registra el hallazgo y su impacto.

**Origen:** revisión del control de reverso de aportes con liquidación aprobada ([E7-10-control-reverso-aportes.md](E7-10-control-reverso-aportes.md)).

## Resumen

En las operaciones con `aplicar_diferido=True`, E0-08 trata **cualquier** `HTTPException` del objetivo como un fallo recuperable. Esto incluye los rechazos definitivos de negocio. La solicitud queda en `Aprobada`, se reintenta cada ciclo sin límite y no hay una vía administrativa para cerrarla.

## Comportamiento verificado en el código

Las referencias son de `app/modules/aprobaciones/servicio.py` en `develop` a la fecha de la revisión.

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

## Recomendación para el responsable de E0-08 (no implementada)

Antes de cambiar nada, hay que medir el impacto en las tres operaciones diferidas, y en su caso en la recuperación entre bases del criterio 7 de `docs/e008.md`.
1. **Separar los rechazos definitivos de los transitorios en la rama diferida.** Una opción es que, si el 4xx ocurre antes de cualquier efecto (sin comprobante), la solicitud quede `Fallida` con el código real, un evento y `APR_SOLICITUD_RESUELTA`, como en la rama no diferida. Hay que definir qué códigos son definitivos y cuáles dependen de un estado que puede cambiar (por ejemplo, permisos revocados temporalmente).
2. **Conservar el motivo real**, por ejemplo en `CodigoError` o en el evento, aunque la solicitud siga en recuperación.
3. **Limitar los reintentos o espaciarlos**, con una alerta al superar el umbral.
4. **Crear una resolución administrativa** para solicitudes `Aprobada` no ejecutables: un permiso específico, un comentario obligatorio, el evento `Aprobada → Fallida`/`Cancelada` y la auditoría.
5. **Corregir `docs/e008.md`** para que describa el comportamiento real.

Mientras tanto, no hay un procedimiento soportado para cerrar estas solicitudes. Cualquier intervención directa en `Seguridad.SolicitudAprobacion` queda fuera del alcance de E7 y requiere autorización expresa.
