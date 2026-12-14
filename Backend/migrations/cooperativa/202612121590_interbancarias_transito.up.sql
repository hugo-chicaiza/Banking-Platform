SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58250,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.InterbancariaResolucion',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.InterbancariaTransitoAuxiliar (
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        VigenciaDesde date NOT NULL,
        IdCuentaContable int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        LadoIngreso varchar(7) NOT NULL CHECK (LadoIngreso IN ('DEBITO','CREDITO')),
        ReferenciaRatificacion varchar(100) NOT NULL CHECK (LEN(TRIM(ReferenciaRatificacion))>0),
        PRIMARY KEY (IdOrganizacion,IdAgencia),
        UNIQUE (IdAgencia,IdCuentaContable)
    );
    CREATE TABLE Transacciones.InterbancariaResolucion (
        IdResolucion bigint IDENTITY PRIMARY KEY,
        IdRecibida bigint NOT NULL,
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL,
        Clave varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Correlacion uniqueidentifier NOT NULL UNIQUE,
        Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Tipo varchar(12) NOT NULL CHECK (Tipo IN ('Asignacion','Devolucion')),
        Huella binary(32) NOT NULL,
        IdCuentaDestino int NULL REFERENCES Cuentas.Cuenta(IdCuenta),
        Motivo nvarchar(250) NULL,
        Referencia varchar(80) COLLATE Latin1_General_100_BIN2 NULL,
        Estado varchar(12) NOT NULL DEFAULT 'Pendiente'
            CHECK (Estado IN ('Pendiente','Aplicada','Rechazada','Cancelada','Revision','Fallida')),
        Activa bit NOT NULL DEFAULT 1,
        IdSolicitud bigint NULL,
        CodigoError varchar(60) NULL,
        FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_TIB_Resolucion_Recibida FOREIGN KEY(IdRecibida,IdOrganizacion,IdAgencia)
            REFERENCES Transacciones.TransferenciaRecibida(IdRecibida,IdOrganizacion,IdAgencia),
        CONSTRAINT UQ_TIB_Resolucion_Clave UNIQUE(IdRecibida,Clave),
        CONSTRAINT CK_TIB_Resolucion_Datos CHECK (
            (Tipo='Asignacion' AND IdCuentaDestino IS NOT NULL AND Motivo IS NULL AND Referencia IS NULL)
            OR (Tipo='Devolucion' AND IdCuentaDestino IS NULL AND LEN(TRIM(Motivo))>0
                AND Motivo IS NOT NULL AND Referencia IS NOT NULL)),
        CONSTRAINT CK_TIB_Resolucion_Activa CHECK (
            (Activa=1 AND Estado IN ('Pendiente','Revision','Aplicada'))
            OR (Activa=0 AND Estado IN ('Cancelada','Rechazada','Fallida')))
    );
    CREATE UNIQUE INDEX UX_TIB_Resolucion_Activa ON Transacciones.InterbancariaResolucion(IdRecibida) WHERE Activa=1;
    CREATE TABLE Transacciones.InterbancariaTransitoConciliacion (
        IdConciliacion bigint IDENTITY PRIMARY KEY,
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
        IdCuentaContable int NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        Cantidad bigint NOT NULL,
        Principal decimal(28,2) NOT NULL,
        SaldoAuxiliar decimal(28,2) NULL,
        Diferencia AS (SaldoAuxiliar-Principal) PERSISTED,
        Resultado varchar(16) NOT NULL CHECK (Resultado IN ('Cuadrada','Diferencia','NoCertificable')),
        Revision varchar(12) NOT NULL CHECK (Revision IN ('NoAplica','Pendiente')),
        Motivo varchar(45) NULL,
        FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        UNIQUE (IdOrganizacion,IdAgencia,IdFechaContable)
    );
    CREATE TABLE Transacciones.InterbancariaTransitoDiferencia (
        IdDiferencia bigint IDENTITY PRIMARY KEY,
        IdConciliacion bigint NOT NULL REFERENCES Transacciones.InterbancariaTransitoConciliacion(IdConciliacion),
        IdRecibida bigint NULL REFERENCES Transacciones.TransferenciaRecibida(IdRecibida),
        IdAsiento int NULL REFERENCES Contabilidad.AsientoContable(IdAsientoContable),
        Codigo varchar(45) NOT NULL,
        CHECK (IdRecibida IS NOT NULL OR IdAsiento IS NOT NULL)
    );
END;
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Resolucion_Inmutable ON Transacciones.InterbancariaResolucion
AFTER UPDATE,DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdResolucion=d.IdResolucion
              WHERE i.IdResolucion IS NULL OR i.IdRecibida<>d.IdRecibida OR i.Actor<>d.Actor
                OR i.Clave<>d.Clave OR i.Correlacion<>d.Correlacion OR i.Tipo<>d.Tipo OR i.Huella<>d.Huella
                OR ISNULL(i.IdCuentaDestino,-1)<>ISNULL(d.IdCuentaDestino,-1)
                OR ISNULL(i.Motivo,N'''')<>ISNULL(d.Motivo,N'''')
                OR ISNULL(i.Referencia,'''')<>ISNULL(d.Referencia,'''')
                OR (d.Estado=''Aplicada'' AND i.Estado<>''Aplicada''))
        THROW 58251,N''El contenido de la resolución es inmutable.'',1;
END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_TransitoConciliacion_Inmutable ON Transacciones.InterbancariaTransitoConciliacion
AFTER UPDATE,DELETE AS BEGIN SET NOCOUNT ON; IF EXISTS(SELECT 1 FROM deleted) THROW 58254,N''La conciliación es evidencia inmutable.'',1; END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_TransitoDiferencia_Inmutable ON Transacciones.InterbancariaTransitoDiferencia
AFTER UPDATE,DELETE AS BEGIN SET NOCOUNT ON; IF EXISTS(SELECT 1 FROM deleted) THROW 58255,N''La diferencia es evidencia inmutable.'',1; END');
COMMIT TRANSACTION;
