SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57711, 'Falta confirmar la base destino de E1-11.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Contabilidad.Feriado', N'U') IS NULL
    THROW 57711, 'Falta el catalogo Contabilidad.Feriado.', 1;
IF COL_LENGTH(N'Contabilidad.Feriado', N'Anulado') IS NULL
    ALTER TABLE Contabilidad.Feriado ADD Anulado bit NOT NULL
        CONSTRAINT DF_Feriado_E111_Anulado DEFAULT (0);
IF COL_LENGTH(N'Contabilidad.Feriado', N'EsExtraordinario') IS NULL
    ALTER TABLE Contabilidad.Feriado ADD EsExtraordinario bit NOT NULL
        CONSTRAINT DF_Feriado_E111_Extraordinario DEFAULT (0);
IF OBJECT_ID(N'Contabilidad.CoberturaFeriado', N'U') IS NULL
    CREATE TABLE Contabilidad.CoberturaFeriado (
        Anio smallint NOT NULL PRIMARY KEY CHECK (Anio BETWEEN 1 AND 9999),
        ConfirmadoPor int NOT NULL,
        FechaConfirmacion datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME()
    );

IF OBJECT_ID(N'Parametros.LimiteOperacion', N'U') IS NULL
BEGIN
    CREATE TABLE Parametros.LimiteOperacion (
        IdLimiteOperacion int IDENTITY PRIMARY KEY,
        CodigoTipoTransaccion varchar(30) NOT NULL
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        IdCanal int NOT NULL REFERENCES Canal.Canal(IdCanal),
        GrupoID int NULL,
        IdAgencia char(3) NULL REFERENCES Organizacion.Agencia(IdAgencia),
        MontoRequiereAprobacion decimal(18,2) NULL,
        MontoMaximoOperacion decimal(18,2) NULL,
        MontoMaximoDiario decimal(18,2) NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_LimiteOperacion_Estado DEFAULT 'A',
        IdSolicitud bigint NULL,
        CreadoPor int NULL,
        FechaCreacion datetime2 NOT NULL CONSTRAINT DF_LimiteOperacion_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT CK_LimiteOperacion_Estado CHECK (Estado IN ('A','C')),
        CONSTRAINT CK_LimiteOperacion_Vigencia CHECK (VigenciaHasta >= VigenciaDesde),
        CONSTRAINT CK_LimiteOperacion_Montos CHECK (
            MontoRequiereAprobacion > 0 AND MontoMaximoOperacion > 0
            AND MontoMaximoDiario > 0 AND (MontoRequiereAprobacion IS NULL OR MontoMaximoOperacion IS NULL OR MontoRequiereAprobacion <= MontoMaximoOperacion)
        )
    );
    CREATE INDEX IX_LimiteOperacion_Busqueda ON Parametros.LimiteOperacion
        (CodigoTipoTransaccion, IdCanal, VigenciaDesde);
END;
COMMIT TRANSACTION;
