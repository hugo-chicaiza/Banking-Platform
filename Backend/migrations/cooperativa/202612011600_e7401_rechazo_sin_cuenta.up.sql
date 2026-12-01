IF OBJECT_ID(N'Transacciones.RechazoVentanillaSinCuenta', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.RechazoVentanillaSinCuenta (
        IdRechazo bigint IDENTITY PRIMARY KEY,
        ClaveIdempotencia char(12) NOT NULL UNIQUE,
        Huella binary(32) NOT NULL,
        CuentaSolicitada int NOT NULL,
        TipoTransaccion varchar(30) NOT NULL REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        IdJornada int NOT NULL REFERENCES Caja.JornadasCaja(IdJornadaCaja),
        IdCajero int NOT NULL,
        Monto decimal(18,2) NOT NULL CHECK (Monto>0),
        CodigoRespuesta char(2) NOT NULL REFERENCES Catalogo.CodigosRespuesta(CodigoRespuesta),
        FechaHora datetime2 NOT NULL,
        Resultado nvarchar(max) NOT NULL CHECK (ISJSON(Resultado)=1)
    );
END;
