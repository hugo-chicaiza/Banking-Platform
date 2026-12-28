-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Caja') AND is_enabled=1)
    THROW 57953, N'Se requiere la politica de aislamiento activa de Caja.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Caja.AtencionSocio', N'U') IS NULL
BEGIN
    CREATE TABLE Caja.AtencionSocio (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AtencionSocio_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAtencion uniqueidentifier NOT NULL,
        IdJornadaCaja int NOT NULL,
        IdCliente int NOT NULL,
        Sesion binary(32) NOT NULL,
        InicioUtc datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        FinUtc datetime2(3) NULL,
        DuracionMs AS DATEDIFF_BIG(millisecond, InicioUtc, FinUtc) PERSISTED,
        CONSTRAINT PK_AtencionSocio PRIMARY KEY (IdEntidad, IdAtencion),
        CONSTRAINT FK_AtencionSocio_Jornada FOREIGN KEY (IdJornadaCaja, IdEntidad)
            REFERENCES Caja.JornadasCaja(IdJornadaCaja, IdEntidad),
        CONSTRAINT FK_AtencionSocio_Cliente FOREIGN KEY (IdCliente, IdEntidad)
            REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
        CONSTRAINT CK_AtencionSocio_Tiempo CHECK (FinUtc >= InicioUtc)
    );
    CREATE INDEX IX_AtencionSocio_Jornada ON Caja.AtencionSocio(IdEntidad, IdJornadaCaja, InicioUtc);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Caja', @level1type=N'TABLE', @level1name=N'AtencionSocio';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Caja
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Caja.AtencionSocio,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Caja.AtencionSocio;');
END;
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Caja')
      AND target_object_id=OBJECT_ID(N'Caja.AtencionSocio') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
    THROW 57954, N'Falta aislamiento de atenciones.', 1;
COMMIT TRANSACTION;
