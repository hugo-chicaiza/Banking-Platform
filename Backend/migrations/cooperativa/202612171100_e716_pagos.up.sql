SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF COL_LENGTH('Cuentas.Retencion','MontoPagado') IS NULL
 THROW 51000,'Falta E605 remanente',1;
IF OBJECT_ID('Cuentas.PagoJudicial') IS NULL
CREATE TABLE Cuentas.PagoJudicial(
 IdSolicitud bigint PRIMARY KEY, IdRetencion bigint NOT NULL REFERENCES Cuentas.Retencion(IdRetencion),
 IdTransaccion bigint NOT NULL UNIQUE, IdAsiento bigint NOT NULL UNIQUE,
 Monto decimal(18,2) NOT NULL CHECK(Monto>0),
 Evidencia varchar(64) NOT NULL UNIQUE CHECK (LEN(Evidencia) = 64),
 IdBeneficiario bigint NOT NULL, IdDestino bigint NOT NULL,
 RegistradoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME()
);

IF NOT EXISTS(SELECT 1 FROM Catalogo.ClaseDocumentoCliente WHERE Codigo='ORDEN_PAGO_JUDICIAL')
 INSERT Catalogo.ClaseDocumentoCliente(Codigo,Nombre,ObligatorioNatural,ObligatorioJuridico,Estado)
 VALUES('ORDEN_PAGO_JUDICIAL','Orden de pago judicial',0,0,'I');
COMMIT;
