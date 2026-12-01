IF OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Transacciones.SecuenciaComprobante)
        THROW 57443, 'La secuencia de comprobantes ya fue utilizada.', 1;
    DROP TABLE Transacciones.SecuenciaComprobante;
END;
