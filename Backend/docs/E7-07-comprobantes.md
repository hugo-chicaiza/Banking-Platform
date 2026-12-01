# PDF de ventanilla

`GET /api/v1/transacciones/{idTransaccion}/comprobante` entrega un PDF
descargable con `Cache-Control: no-store`. Requiere `trx-comprobante`
en WorkOS y una jornada del cajero en su agencia operativa. El endpoint
oculta con HTTP 404 los comprobantes ajenos.

Cada descarga confirmada registra una impresión. La segunda y las
siguientes exponen la marca REIMPRESIÓN con la identidad de quien
descarga y la hora. El registro de impresión y el evento en
`Auditoria.EventoPendiente` se confirman juntos. Si la auditoría falla,
la solicitud falla y se revierte el registro.

El PDF usa únicamente la terminación enmascarada de la cuenta. El
depósito de ventanilla carece de identidad persistida y verificada del
depositante. Por eso el comprobante omite el saldo y el nombre de
quien entregó el efectivo. La identidad del cajero y la de quien
genera la copia sí proceden de los registros del sistema.

## Contrato propuesto para identidad presencial

La operación puede consumir una referencia opaca `idVerificacionPresencial`
emitida por el mecanismo institucional cuando esté definido. La referencia
se vincula a la jornada, cuenta y cajero. El servidor comprueba su vigencia
y obtiene el sujeto verificado. La entrada del cajero por sí sola carece de
valor como evidencia. La verificación nunca se infiere de una coincidencia
de nombre o del identificador de la cuenta.

| Clasificación resuelta por el servidor | Referencia mínima | Acceso al saldo posterior |
| --- | --- | --- |
| Titular | `IdCliente` del titular y referencia de verificación | Solo bajo la política aprobada |
| Autorizado | `IdCliente` y `IdCuentaAutorizado` vigente para la operación | Solo si la autorización permite consultar el saldo |
| Tercero | `IdCliente` si existe o referencia institucional opaca para una persona sin ficha | Se omite siempre |

La transacción conserva la clasificación y referencias, junto con el actor y
el momento ya auditados. Evitar copias de documentos, biometría o números
completos de identificación en transacciones, eventos y PDF. Para mostrar un
saldo posterior autorizado usar el saldo del movimiento persistido, nunca el
saldo actual al reimprimir. Comprobar también el permiso de quien reimprime.

Queda por confirmar qué evidencia acredita la presencia y quién emite y
custodia la referencia de un tercero sin ficha, así como la regla para mostrar
el nombre en la copia entregada. Hasta entonces el contrato HTTP actual conserva
la omisión del saldo para depósitos y reimpresiones.
