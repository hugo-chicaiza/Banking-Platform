# CLI-I05 · Requisitos por producto y excepción temporal (#947)

Cada cooperativa decide qué exige antes de dar cada subproducto. Sin configuración no cambia
nada: las aperturas siguen dependiendo solo de la habilitación general del cliente.

## Qué se puede exigir

| Código | Se cumple cuando | Admite excepción |
|---|---|---|
| `DOMICILIO` | Hay una dirección principal activa | No |
| `ACTIVIDAD_ECONOMICA` | La ficha tiene actividad económica | No |
| `SITUACION_FINANCIERA` | Hay una situación financiera vigente | No |
| `CORREO_VERIFICADO` | El correo principal está verificado | Sí |
| `IDENTIDAD_VERIFICADA` | Una consulta de identidad encontró a la persona | Sí |
| `DOCUMENTO:<clase>` | Hay un archivo limpio y vigente de esa clase | Sí, salvo identidad y consentimiento |

- Cada requisito aplica a `Ambos`, `Natural` o `Juridico`.
- Un documento puede tener antigüedad máxima, en días desde que se subió.
- El documento de identidad se pide solo a quien se identifica con él: pasaporte o cédula.
- Una clase de documento retirada del catálogo deja de exigirse, porque ya no se puede subir.
- Ser persona expuesta políticamente no es un requisito ni bloquea por sí solo.

## Dónde se comprueba

Dentro de la transacción que da el producto: apertura de cuenta (también por lote), activación
con el primer depósito, cambio de subproducto, emisión de tarjeta y solicitud de crédito. Reponer
o renovar una tarjeta no cuenta como producto nuevo. Si falta algo responde
`409 REQUISITOS_PRODUCTO_PENDIENTES` y nombra lo que falta; `bloqueos` trae los códigos.

## Rutas

| Ruta | Uso | Roles |
|---|---|---|
| `GET /productos/subproductos/{id}/requisitos` | Lo configurado y lo disponible | `prd-consultar` |
| `PUT /productos/subproductos/{id}/requisitos` | Reemplaza el conjunto | ADMIN |
| `GET /clientes/{id}/requisitos-producto/{idSubProducto}` | Qué le falta a un cliente | ASESOR, SUPERVISOR, ADMIN |
| `POST /clientes/{id}/excepciones-requisito` | Pide la excepción (202) | ASESOR, SUPERVISOR, ADMIN |

El `PUT` lleva la `huella` que devolvió la consulta: si otra persona cambió los requisitos,
responde `409 REQUISITOS_CAMBIARON`. Cada cambio queda en la bitácora con el antes y el después.

## Excepción

- La pide una persona y la aprueba otra, por la cola de aprobaciones (`CLI-EXCEPCION`).
- Dura como máximo cinco días laborables, contados desde el día siguiente a la solicitud, con los
  feriados de la agencia del cliente.
- Vale para todos los productos que exijan ese requisito.
- Hay una sola por cliente y requisito: no se renueva encadenando solicitudes.
- Quien aprueba ve el nivel de riesgo del cliente.

Vencida la excepción, no se dan más productos hasta cumplir el requisito. Un producto que ya se
abrió con ella no se restringe solo: falta decidirlo.

## Migraciones

1. `cooperativa/202701021400_cli_i05_requisitos_producto`: tablas
   `ProductosFinancieros.SubProductoRequisito` y `Clientes.ExcepcionRequisito`.
2. `seguridad/202701021401_cli_i05_excepcion_aprobacion`: operación y evento de la excepción.

Se aplican antes de desplegar: las aperturas leen las tablas nuevas.
