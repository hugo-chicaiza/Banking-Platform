# D10 · Guía para el frontend: banderas sensibles y PAR-CANCELAR

Para el equipo del frontend. Describe lo que cambia en la API con D10 y cómo debe tratarlo
la interfaz. El backend no cambia rutas ni esquemas de respuesta existentes; solo añade la
respuesta `202` al `DELETE` de valores y la operación `PAR-CANCELAR` en la bandeja.

Contrato versionado: `Backend/contract/parametros.json` (operación
`DELETE /api/v1/parametros/{clave}/valores/{id_valor}`, nueva respuesta `202` con el
esquema `SolicitudAceptada`). `aprobaciones.json` no cambia: `codigoTransaccion` es una
cadena y `PAR-CANCELAR` es un valor nuevo.

## 1. Cancelar un valor programado: `202` o `204`

`DELETE /api/v1/parametros/{clave}/valores/{idParametroValor}?idAgencia={agencia}` (sin
`idAgencia` para un valor institucional). Requiere ADMIN, como antes.

| Respuesta | Cuándo | Qué hacer |
| --- | --- | --- |
| `204` sin cuerpo | Parámetro no sensible (`esSensible: false`) | Igual que antes: el valor quedó cancelado. Recargar el detalle. |
| `202` `{"idSolicitud": n, "estado": "Pendiente", "requiereAprobacion": true}` | Parámetro sensible (`esSensible: true`) | **No** quitar el valor de la lista. Sigue programado hasta que otra persona apruebe. Mostrar «Cancelación enviada a aprobación (solicitud n)» y un enlace a la solicitud en la bandeja. |

La interfaz debe decidir por el código de estado y no suponer el resultado por `esSensible`.
El detalle `GET /api/v1/parametros/{clave}` ya trae `esSensible` para avisar antes de
confirmar, por ejemplo: «Este parámetro es sensible: la cancelación necesita la aprobación
de otra persona».

Un `202` no cambia nada todavía. Al aprobarse, el valor pasa a `estado: "C"` y el valor
anterior recupera su fin de vigencia; nada se borra, todo sigue en `historial`.

## 2. PAR-CANCELAR en la bandeja de aprobaciones

Se lista, se consulta, se aprueba, se rechaza y se cancela con las rutas existentes de
`/api/v1/aprobaciones`, igual que `PAR-EDITAR`. Usar `puedeAprobar`, `puedeRechazar` y
`puedeCancelar` de la respuesta; no calcular permisos en el cliente.

| Campo | Valor |
| --- | --- |
| `codigoTransaccion` | `PAR-CANCELAR` |
| `tipoObjetivo` | `Parametro` |
| `idObjetivo` | la clave del parámetro |
| `idAgencia` | la agencia del valor, o `null` si es institucional |
| `antes` | `{clave, idAgencia, cancelado: {idParametroValor, valor, vigenciaDesde, vigenciaHasta, estado: "A"}, anterior: {...} \| null}` |
| `despues` | lo mismo con `cancelado.estado: "C"` y `anterior.vigenciaHasta` con el fin que recuperará |

Texto sugerido: «Cancelar el valor *valor* de *clave* (agencia *x*) programado desde
*fecha*. Al aprobar, vuelve a regir *anterior.valor* hasta *despues.anterior.vigenciaHasta*
(o sin fin)».

Quién aprueba (no cambia respecto de `PAR-EDITAR`): otra persona con el permiso efectivo
`parametros:aprobar` y alcance sobre la agencia. El ADMIN sin CAJERO ni ASESOR tiene
alcance global.

## 3. Encender y apagar banderas sensibles

Seis banderas de ventanilla son sensibles con D10: `FUNCION_CAJA_DEPOSITO`,
`FUNCION_CAJA_RETIRO`, `FUNCION_CAJA_APORTE`, `FUNCION_CAJA_PAGO_REDENCION`,
`FUNCION_TRANSACCION_REVERSO` y `FUNCION_CAJA_TRANSFERENCIA`. Ya lo eran
`FUNCION_CAJA_HORARIO` y `FUNCION_COMISION_IMPUESTO`.

- Encender o apagar = programar un valor `true` o `false` con
  `POST /api/v1/parametros/{clave}/valores` (`{"valor": "true", "vigenciaDesde": "AAAA-MM-DD", "idAgencia": "001"}`).
  Para una clave sensible responde `202` con `SolicitudAceptada`; el cambio solo existe
  cuando otra persona lo aprueba. Mostrarlo como pendiente, no como hecho.
- Corregir un valor futuro todavía no vigente: cancelarlo (sección 1) y programar otro
  cuando la cancelación esté aprobada. Mientras haya una solicitud en curso sobre la misma
  clave y agencia (de programar o de cancelar), la segunda responde
  `409 SOLICITUD_YA_PENDIENTE`.
- No hay otra vía: los scripts de SSMS ya no escriben estas banderas.

## 4. Errores y cómo presentarlos

| Código | Dónde | Significado | Acción en la interfaz |
| --- | --- | --- | --- |
| `403 SIN_PERMISO` | `POST`/`DELETE` de valores | No es ADMIN | Ocultar la acción a quien no es ADMIN |
| `404 VALOR_NO_ENCONTRADO` | `DELETE` | El valor no existe en ese alcance (`idAgencia`) | Recargar el detalle |
| `409 VALOR_YA_VIGENTE` | `DELETE` y aprobación | El valor ya empezó a regir | Explicar que se corrige programando un valor nuevo. Si ocurre al aprobar, la solicitud queda `Fallida` |
| `409 VALOR_CANCELADO` | `DELETE` | Ya estaba cancelado | Recargar |
| `409 CADENA_VIGENCIAS_INVALIDA`, `409 VIGENCIA_DESACTUALIZADA` | `DELETE` | Los valores cambiaron mientras tanto | Recargar y volver a intentar |
| `409 SOLICITUD_YA_PENDIENTE` | `POST`/`DELETE` de un parámetro sensible | Ya hay una solicitud en curso sobre esa clave y agencia | Enlazar a la bandeja; no reintentar |
| `409 APROBACION_NO_REQUERIDA` | Aprobación | El parámetro dejó de ser sensible | La solicitud no se aplica; recargar |
| `403 APROBADOR_ES_SOLICITANTE` | Aprobación | Nadie aprueba lo propio | `puedeAprobar` ya lo impide; mostrar el mensaje |
| `403 SIN_PERMISO`, `404 SOLICITUD_NO_ENCONTRADA` | Aprobación | Sin permiso o sin alcance | Mensaje genérico |
| `409 SOLICITUD_DESACTUALIZADA` | Aprobación | El parámetro cambió después de la solicitud | La solicitud queda `Fallida`; crear otra si sigue haciendo falta |
| `503 OPERACION_NO_CONFIGURADA` | `POST`/`DELETE` sensible y aprobación | Falta en SeguridadDB la migración de PAR-CANCELAR, o los cambios de parámetros están congelados por una ventana de mantenimiento | «Cambios de parámetros no disponibles por el momento»; no reintentar en bucle. Rechazar y cancelar siguen disponibles |
| `404 FUNCION_NO_DISPONIBLE` | Depósito, retiro, aporte, redención, transferencia, solicitud de reverso | La bandera está apagada en esa agencia | «Operación no habilitada en esta agencia». Nada se registró: no reintentar |

Una solicitud `Fallida` muestra su `codigoError`. Puede ser `VALOR_YA_VIGENTE`,
`SOLICITUD_DESACTUALIZADA` o, en un reverso u operación monetaria que se aplica con la
bandera apagada, `FUNCION_NO_DISPONIBLE`.

## 5. Reintentos idempotentes con la bandera apagada

Las operaciones de ventanilla usan `registroUnico`. Si una respuesta se pierde (por un corte
de red), el reintento debe enviar **el mismo cuerpo** con el mismo `registroUnico`, desde la
misma jornada y con el mismo cajero:

- Si la operación se registró, el reintento responde `200` con el encabezado
  `Idempotent-Replay: true` y el comprobante original, **aunque la bandera se haya apagado
  después**. Mostrar el comprobante; no es una operación nueva.
- Si no se registró y la bandera está apagada, responde `404 FUNCION_NO_DISPONIBLE`: no
  hubo efecto. No reintentar.
- Si cambia el tipo, la cuenta, el monto, el cuerpo, la agencia, la jornada o el cajero,
  responde `409 REGISTRO_UNICO_REUTILIZADO`. No reutilizar un `registroUnico` para otra
  operación.

Cuadre, conteo, devolución de efectivo, autorización de diferencias y cierre de jornada no
dependen de ninguna bandera: deben seguir disponibles con las operaciones apagadas.
