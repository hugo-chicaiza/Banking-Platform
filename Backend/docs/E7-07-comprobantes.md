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
