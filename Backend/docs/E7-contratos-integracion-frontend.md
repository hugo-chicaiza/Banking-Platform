# E7 · Contratos de integración para el frontend

Para quien implementa las pantallas de ventanilla en `banking-platform-front`. Fecha: 12-12-2026.

## Qué está integrado y qué no

| Contrato | Rama del backend | Estado |
| --- | --- | --- |
| E7-10 aporte, consulta de certificados y pago de redención | `feat/e7-10-aporte-ventanilla` | Implementado y probado en local. **No integrado en `develop`** |
| E7-08 reverso del aporte y comprobante de reverso | `feat/e7-10-aporte-ventanilla` | Igual que la fila anterior |
| E7-13 `409 BOVEDA_SIN_EFECTIVO` | `fix/e7-13-boveda-sin-efectivo` | Implementado en local. **No integrado** y pendiente de acuerdo con el responsable de Bóveda |
| E7-11 transferencia interna | `develop` | Integrado. Ver `docs/E7-11-integracion-VENT.md` |
| E7-06 espera de autorización | `develop` | Integrado. El front ya lo consume en `useEnvioVentanilla` |

El esquema exacto está en `Backend/contract/caja.json`, exportado desde la rama E7-10. No hace falta ningún mock. Mientras una función esté apagada, el backend responde `404 FUNCION_NO_DISPONIBLE`, y la pantalla debe mostrarlo como «función no disponible».

## Convenciones comunes

- Las rutas parten de `/api/v1`, usan camelCase y responden errores `application/problem+json` con `code`, `detail` y, a veces, `bloqueos: string[]`.
- Los importes de las respuestas son números (`Money`), igual que en el resto de caja. En el cuerpo, `monto` es un número positivo con hasta dos decimales.
- Todas las operaciones de ventanilla son idempotentes por `registroUnico`:
  - Si se reenvía el mismo cuerpo con la misma clave, la respuesta es `200` con el mismo comprobante.
  - Si se usa la misma clave con otro cuerpo, la respuesta es `409`.
- Un `202` trae `idSolicitud`. Se consulta con `GET /caja/solicitudes/{idSolicitud}` hasta que llegue a `Ejecutada` (E7-06, flujo ya existente).
- Las operaciones exigen el rol CAJERO y una jornada ABIERTA propia (`/caja/jornadas/{idJornada}/...`).

## E7-10 · Consulta para la pantalla de aporte

`GET /caja/cuentas/{idCuenta}/certificados`. Rol CAJERO. No admite parámetros de consulta (si llegan, responde `400`). Envía `Cache-Control: no-store`.

```json
{
  "estado": "PendienteDeposito",
  "minimoPrimerAporte": 50.0,
  "montoAdicionalPermitido": 100.0,
  "redencionPorPagar": null
}
```

- **`montoAdicionalPermitido`:** es el tope disponible y debe mostrarse (#406). Si es `null`, el capital social al cierre no está disponible y el aporte se rechazará con `409 CAPITAL_SOCIAL_NO_DISPONIBLE`.
- **`minimoPrimerAporte`:** aplica solo mientras `estado` sea `PendienteDeposito`.
- **`redencionPorPagar`:** es `{ "idRedencion": 41, "montoAutorizado": 90.0 }` cuando hay una redención aprobada por pagar en efectivo, y `null` cuando no la hay. Cuando existe, ya no se aceptan aportes.
- **Cuenta que no es de certificados, o de otra agencia:** `404 CUENTA_NO_ENCONTRADA`.

## E7-10 · Registrar un aporte

`POST /caja/jornadas/{idJornada}/aportes` (`CAJAporteCertificado`). Bandera: `FUNCION_CAJA_APORTE`.

El cuerpo es el mismo que el del depósito (`DepositoVentanilla`):

```json
{
  "idCuenta": 501,
  "monto": 60.0,
  "registroUnico": "A1B2C3D4E5F6",
  "desglose": [{ "idDenominacion": 3, "cantidad": 6 }],
  "depositante": { "rol": "Titular", "idCliente": 77 },
  "observacion": "opcional"
}
```

- **Respuesta:** `201` con `Comprobante` y `tipoTransaccion: "Aporte_Certificado"`. No incluye `saldoDisponible`.
- **Otras respuestas posibles:** `200` en una repetición idempotente, `202` si se necesita autorización por monto.
- **Activación:** el primer aporte que alcanza el mínimo activa la cuenta.
- **Imprimir:** `GET /transacciones/{idTransaccion}/comprobante`. La operación aparece como «Aporte a certificados».
- **Cuenta de certificados por las rutas comunes:** un depósito o un retiro común sigue respondiendo `409 CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO`. Hay que usar esta ruta.

| Código | HTTP | Qué mostrar |
| --- | --- | --- |
| `TOPE_APORTES_EXCEDIDO` | 422 | `bloqueos[0]` trae `Monto permitido: USD x.xx` |
| `MONTO_BAJO_APERTURA` | 422 | El primer aporte no alcanza el mínimo |
| `CUENTA_SIN_APORTES` | 409 | La cuenta no admite aportes (no activa, o con redención aprobada) |
| `CAPITAL_SOCIAL_NO_DISPONIBLE` | 409 | No se puede verificar el tope; intentar más tarde |
| `CUENTA_NO_ENCONTRADA` | 404 | No es una cuenta de certificados de la agencia |
| `FUNCION_NO_DISPONIBLE` | 404 | Función apagada |
| `CONFIGURACION_INCOMPLETA` | 503 | Falta la plantilla contable o el catálogo VENT |

El resto de los rechazos son los mismos del depósito (desglose, jornada, límites de efectivo).

## E7-10 · Pagar la redención en efectivo

Se usa la ruta del retiro, `POST /caja/jornadas/{idJornada}/retiros`, con `idRedencion`. Bandera: `FUNCION_CAJA_PAGO_REDENCION`.

```json
{
  "idCuenta": 501,
  "monto": 90.0,
  "registroUnico": "B1C2D3E4F5A6",
  "idRedencion": 41,
  "idClientePresentante": 77,
  "tipoDocumentoVerificado": "C",
  "numeroDocumentoVerificado": "0102030405"
}
```

- **Datos del cuerpo:** `idRedencion` y `monto` salen de `redencionPorPagar` en la consulta anterior. El monto debe ser exactamente el autorizado.
- **Desglose:** en jornadas trazadas se envía el `desglose`, igual que en un retiro.
- **Quién cobra:** solo el titular o un autorizado vigente, con su documento revisado.
- **Respuesta:** `201` con `tipoTransaccion: "Redencion_Certificado"`. El comprobante muestra «Pago de redención de certificados».
- **Reverso:** el pago **no** se reversa. La pantalla de reverso no debe ofrecerlo.
- **Transferencia:** `idRedencion` en `/transferencias` se rechaza con `400`. Este campo no forma parte de ese contrato.

| Código | HTTP | Qué mostrar |
| --- | --- | --- |
| `MONTO_REDENCION_DISTINTO` | 422 | `bloqueos[0]` trae `Monto autorizado: USD x.xx`. Volver a consultar |
| `REDENCION_NO_COINCIDE` | 409 | `idRedencion` no es la redención de la cuenta |
| `REDENCION_NO_APROBADA` | 409 | La cuenta no tiene una redención aprobada |
| `REDENCION_SIN_MONTO_AUTORIZADO` | 409 | No queda importe por pagar hoy (por ejemplo, ya se pagó) |
| `COMPENSACION_NO_DISPONIBLE` | 409 | La redención tiene deudas; no se paga en caja |
| `PERSONA_NO_AUTORIZADA` | 422 | Quien se presenta no puede cobrar |
| `CUENTA_NO_ACTIVA` | 409 | La cuenta está inactiva; se paga a ahorro (E6-09) |
| `FUNCION_NO_DISPONIBLE` | 404 | Función apagada |

## E7-08 · Reverso del aporte y comprobante de reverso

El contrato del reverso no cambia: `POST /transacciones/{idTransaccion}/reverso` con `{ "motivo": "...", "desglose": [...] }`, que responde `202` con `idSolicitud`. Otra persona lo aprueba en E0-08.

- **Tipos reversables:** ahora incluyen el `Aporte_Certificado`. Las piezas del desglose son las que se devuelven al cliente y deben sumar el monto.
- **Reverso del primer aporte:** devuelve la cuenta a `PendienteDeposito`.
- **Casos no reversables:** `409 REVERSO_NO_SOPORTADO` en un `Redencion_Certificado`, y también en un aporte cuya cuenta ya tiene una liquidación aprobada, esté pendiente de pago o pagada (control interno; ver `E7-10-control-reverso-aportes.md`). La pantalla debe mostrar el `detail` y no ofrecer reintento. Si la liquidación se aprueba después de solicitar el reverso, al aprobar el reverso la respuesta es `503 APROBACION_PENDIENTE_RECUPERACION`, no `409`. El reverso no se aplica, y la solicitud queda `Aprobada` hasta que E0-08 tenga una vía de cierre (ver `E0-08-hallazgo-rechazo-definitivo-diferido.md`). La pantalla debe conservar el ID, consultar la misma solicitud y no crear otra.
- **Comprobante de reverso (nuevo).** Se descarga con `GET /transacciones/{idEspejo}/comprobante`, usando el id del **espejo**.
  - Requiere el mismo permiso `trx-comprobante`. Puede imprimirlo el cajero dueño de la jornada en la que se ejecutó el reverso.
  - El PDF se titula «Comprobante de reverso» y muestra:
    - la operación (por ejemplo, «Reverso de aporte a certificados»);
    - el comprobante reversado;
    - la comisión y el impuesto devueltos.
  - El cajero encuentra `idEspejo` en `GET /caja/jornadas/{idJornada}/movimientos` (CAJ12): es el movimiento con `codigoTipoMovimiento` `REVERSO_DEPOSITO` o `REVERSO_RETIRO`, y su `idTransaccion`.
  - Para supervisor, auditor y contador, el detalle `GET /transacciones/{id}` trae `reverso.idTransaccion`.
- **Cuadre:** descuenta el reverso de los depósitos o de los retiros.

## E7-13 · Bóveda sin efectivo (rama aparte, sin integrar)

Al crear o ejecutar una solicitud de movimiento de bóveda:
- Si el egreso supera el saldo de la bóveda: `409 BOVEDA_SIN_EFECTIVO` («El monto supera el saldo de la bóveda.»). Antes respondía `422 SALDO_INSUFICIENTE`.
- Si el saldo alcanza pero faltan piezas de una denominación: se mantiene `422 SALDO_INSUFICIENTE`.

`mensajeErrorOperacion` en `features/boveda` ya muestra el `detail` de cualquier 409, así que no requiere cambios. El abastecimiento de ATM no cambia (`422 BOVEDA_SIN_DENOMINACION`).

## Pendientes que no son del frontend

- Las banderas están apagadas y las filas VENT tienen `Permitido=0`.
- Faltan la aprobación contable de `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` y la confirmación de la hoja `3103` en el ambiente.
- Hasta entonces, el ambiente responde `404 FUNCION_NO_DISPONIBLE` o `503 CONFIGURACION_INCOMPLETA`. Es el comportamiento esperado, no un error de la pantalla.
