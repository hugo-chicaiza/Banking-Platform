# Impresión de comprobantes de ventanilla

Depósitos, retiros y transferencias internas se entregan en PDF de una página de 80 mm de ancho. La altura se calcula con el contenido de cada ejemplar. El encabezado muestra EnquoCoop, el nombre institucional si es distinto y el RUC si est? configurado. Los importes se muestran en formato ecuatoriano con dos decimales, y las fechas usan la hora continental de Ecuador.

La aplicación conserva `GET /api/v1/transacciones/{id}/comprobante`, el tipo `application/pdf` y el nombre de descarga actual. El frontend puede seguir abriendo el PDF en su visor, respetando el tamaño de página del documento. Para imprimir en rollo de 80 mm, usa tamaño real (100 %) y selecciona ese ancho de papel en el controlador. La disponibilidad del tamaño de papel depende de la impresora. El visor debe mostrar el documento fuera de un contenedor con tamaño A4 fijo si usa una vista propia.

La consulta de impresión registra una impresión cada vez que se genera un ejemplar. Imprime o descarga desde el mismo PDF abierto si necesitas volver a enviarlo a la impresora sin hacer otra solicitud. Una nueva solicitud conserva el control de autorización y genera un documento marcado como reimpresión, con las reglas vigentes para ocultar el saldo. En transferencias, el total debitado incluye solo la comisión e impuesto del origen. En depósitos, el total acreditado es el monto menos el cobro debitado de esa cuenta. Estos totales se calculan para presentación a partir de los importes asentados.

## Verificaci?n local

Pasaron 34 pruebas de comprobantes y seguridad PDF. Se renderizaron tres ejemplos ficticios de una p?gina a 80 mm de ancho. Las alturas fueron 113,20 mm para dep?sito, 114,20 mm para retiro reimpreso y 123,60 mm para transferencia interna. Se verificaron los m?rgenes, la ausencia de solapamientos y la omisi?n del saldo en la copia. No se prob? una impresora f?sica.
