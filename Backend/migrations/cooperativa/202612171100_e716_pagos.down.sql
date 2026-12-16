SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Cuentas.PagoJudicial)
 THROW 51000,'Existen pagos judiciales',1;
IF EXISTS(SELECT 1 FROM Clientes.ClienteArchivo WHERE ClaseDocumento='ORDEN_PAGO_JUDICIAL') THROW 51000,'Existen documentos',1;
DELETE Catalogo.ClaseDocumentoCliente WHERE Codigo='ORDEN_PAGO_JUDICIAL' AND Estado='I';
DROP TABLE Cuentas.PagoJudicial;
COMMIT;
