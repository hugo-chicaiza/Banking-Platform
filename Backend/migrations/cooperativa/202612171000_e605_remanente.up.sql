SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF COL_LENGTH('Cuentas.Retencion','MontoPagado') IS NULL
BEGIN
 ALTER TABLE Cuentas.Retencion ADD MontoPagado decimal(18,2) NOT NULL CONSTRAINT DF_Retencion_Pagado DEFAULT 0,
 IdEventoBloqueo bigint NULL CONSTRAINT FK_Retencion_Bloqueo REFERENCES Cuentas.CuentaEvento(IdCuentaEvento);
 EXEC(N'UPDATE Cuentas.Retencion SET MontoPagado=Monto WHERE Estado=''Ejecutada''');
 EXEC(N'ALTER TABLE Cuentas.Retencion ADD CONSTRAINT CK_Retencion_Pagado CHECK (MontoPagado BETWEEN 0 AND Monto AND (Estado<>''Activa'' OR MontoSolicitado>Monto OR MontoPagado<Monto))');
END;
EXEC(N'CREATE OR ALTER VIEW Cuentas.vw_RetenidoDescuadrado AS
    SELECT c.IdCuenta,c.SaldoRetenido,ISNULL(SUM(r.Monto-r.MontoPagado),0) AS SumaRetenciones
    FROM Cuentas.Cuenta c LEFT JOIN Cuentas.Retencion r ON r.IdCuenta=c.IdCuenta AND r.Estado=''Activa''
    GROUP BY c.IdCuenta,c.SaldoRetenido HAVING c.SaldoRetenido<>ISNULL(SUM(r.Monto-r.MontoPagado),0)');
IF NOT EXISTS(SELECT 1 FROM Catalogo.ClaseDocumentoCliente WHERE Codigo='LEVANTAMIENTO_JUDICIAL')
 INSERT Catalogo.ClaseDocumentoCliente(Codigo,Nombre,ObligatorioNatural,ObligatorioJuridico,Estado)
 VALUES('LEVANTAMIENTO_JUDICIAL','Levantamiento judicial',0,0,'I');
COMMIT;
