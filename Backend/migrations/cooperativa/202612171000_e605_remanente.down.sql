SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF EXISTS(SELECT 1 FROM Cuentas.Retencion WHERE IdEventoBloqueo IS NOT NULL OR (MontoPagado>0 AND Estado<>'Ejecutada'))
 THROW 51000,'Existen datos judiciales dependientes',1;
EXEC(N'CREATE OR ALTER VIEW Cuentas.vw_RetenidoDescuadrado AS
    SELECT c.IdCuenta,c.SaldoRetenido,ISNULL(SUM(r.Monto),0) AS SumaRetenciones
    FROM Cuentas.Cuenta c LEFT JOIN Cuentas.Retencion r ON r.IdCuenta=c.IdCuenta AND r.Estado=''Activa''
    GROUP BY c.IdCuenta,c.SaldoRetenido HAVING c.SaldoRetenido<>ISNULL(SUM(r.Monto),0)');
ALTER TABLE Cuentas.Retencion DROP CONSTRAINT CK_Retencion_Pagado,DF_Retencion_Pagado,FK_Retencion_Bloqueo;
ALTER TABLE Cuentas.Retencion DROP COLUMN MontoPagado,IdEventoBloqueo;
IF EXISTS(SELECT 1 FROM Clientes.ClienteArchivo WHERE ClaseDocumento='LEVANTAMIENTO_JUDICIAL')
 THROW 51000,'Hay levantamientos registrados',1;
DELETE Catalogo.ClaseDocumentoCliente WHERE Codigo='LEVANTAMIENTO_JUDICIAL' AND Estado='I';
COMMIT;
