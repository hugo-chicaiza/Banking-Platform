SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Caja.AtencionSocio', N'U') IS NULL
BEGIN
    CREATE TABLE Caja.AtencionSocio (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AtencionSocio_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAtencion uniqueidentifier NOT NULL,
        IdJornadaCaja int NOT NULL REFERENCES Caja.JornadasCaja(IdJornadaCaja),
        IdCliente int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
        Sesion binary(32) NOT NULL,
        InicioUtc datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        FinUtc datetime2(3) NULL,
        DuracionMs AS DATEDIFF_BIG(millisecond, InicioUtc, FinUtc) PERSISTED,
        CONSTRAINT PK_AtencionSocio PRIMARY KEY (IdEntidad, IdAtencion),
        CONSTRAINT CK_AtencionSocio_Tiempo CHECK (FinUtc >= InicioUtc)
    );
    CREATE INDEX IX_AtencionSocio_Jornada ON Caja.AtencionSocio(IdEntidad, IdJornadaCaja, InicioUtc);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Caja', @level1type=N'TABLE', @level1name=N'AtencionSocio';
END;
COMMIT TRANSACTION;
