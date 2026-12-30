# GOB-I02 · Aportes, certificados y verificación pública

## Aporte

- **Motivo.** El servidor lo decide con la tabla 33 de la SEPS: `NS` si el cliente no tiene aportes, `CA` si ya tiene. Si la petición trae otro, responde 422 `MOTIVO_NO_CORRESPONDE`.
- **Tope individual.** Suma todas las cuentas de aportación del cliente y se calcula con el titular bloqueado. El porcentaje sale de `CTA_APORTE_TOPE_PORCENTAJE` y nunca pasa del 5 %, aunque el parámetro diga más.
- **Capital mínimo.** `capitalSocial` en el control anual de redenciones compara el capital a la fecha contable con `CTA_CAPITAL_SOCIAL_MINIMO`. `CTA_CAPITAL_MINIMO_EXENTO` apaga la alerta. Si faltan los parámetros, no se informa.

## Libro de certificados

Cada aporte completado emite un certificado en la misma transacción (`cuentas/certificados_libro.py`): si falla uno, no queda el otro. El número es correlativo por entidad.

| Hecho | Estado | Motivo |
|---|---|---|
| Aporte | `VIGENTE` | `NS` o `CA` |
| Reverso del aporte | `ANULADO` | — |
| Pago completo de la redención | `REDIMIDO` | `RV`, `PE`, `PF` o `PJ` |

La huella SHA-256 detecta un cambio en los datos del certificado. Es una firma simulada: no tiene validez legal. Los aportes anteriores a la migración no tienen certificado.

## Verificación pública

`POST /api/v1/verificacion/documentos`, sin sesión. Cada copia impresa lleva un código aleatorio de 128 bits y la base guarda solo su hash. Todo código inválido recibe el mismo 404 `CODIGO_NO_VALIDO`. El límite de peticiones es propio, por IP.

Para agregar un tipo de documento:

1. Escriba una función `publicar(conn, id) -> Contenido | None` que devuelva solo los campos necesarios, con los datos personales enmascarados. `None` se responde como código no válido.
2. Regístrela en `TIPOS` de `verificacion/service.py`.
3. Al generar el documento, llame a `codigos.emitir(conn, tipo, id)` e imprima el código.

La pantalla muestra los `campos` que reciba; no hay que cambiarla.

## Despliegue

Aplique las migraciones antes que el código, porque el aporte exige las tablas nuevas:

1. `cooperativa/202612301200_gob_i02_certificados`
2. `cooperativa/202612301201_gob_i02_capital_valores`
3. `seguridad/202612301202_gob_i02_evento_certificado`

La reversa de la primera se niega si ya hay certificados emitidos.
