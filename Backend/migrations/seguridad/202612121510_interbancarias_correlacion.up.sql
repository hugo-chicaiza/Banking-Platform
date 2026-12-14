SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58210, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.SolicitudAprobacion', N'U') IS NULL
    THROW 58211, N'Falta E0-08 en SeguridadDB.', 1;
IF OBJECT_ID(N'Seguridad.InterbancariaCorrelacion', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.InterbancariaCorrelacion (
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Correlacion uniqueidentifier NOT NULL,
        Operacion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
        TipoObjetivo varchar(40) NOT NULL,
        IdObjetivo varchar(60) NOT NULL,
        IdAgencia char(3) NOT NULL,
        Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Huella binary(32) NOT NULL,
        IdSolicitud bigint NULL REFERENCES Seguridad.SolicitudAprobacion(IdSolicitud),
        Cerrada bit NOT NULL,
        FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_TIB_Correlacion PRIMARY KEY (IdOrganizacion, Correlacion),
        CONSTRAINT CK_TIB_Correlacion_Estado CHECK (
            (Cerrada=1 AND IdSolicitud IS NULL) OR (Cerrada=0 AND IdSolicitud IS NOT NULL))
    );
    CREATE UNIQUE INDEX UX_TIB_Correlacion_Solicitud ON Seguridad.InterbancariaCorrelacion(IdSolicitud)
        WHERE IdSolicitud IS NOT NULL;
    EXEC(N'CREATE TRIGGER Seguridad.trg_TIB_Correlacion_Inmutable ON Seguridad.InterbancariaCorrelacion
    AFTER UPDATE, DELETE AS BEGIN SET NOCOUNT ON; THROW 58212, N''La correlación interbancaria es inmutable.'', 1; END');
END
ELSE IF ISNULL(COL_LENGTH('Seguridad.InterbancariaCorrelacion', 'Huella'), -1) <> 32
    OR COL_LENGTH('Seguridad.InterbancariaCorrelacion', 'Cerrada') IS NULL
    THROW 58211, N'Instalación de correlación incompatible.', 1;
COMMIT TRANSACTION;
