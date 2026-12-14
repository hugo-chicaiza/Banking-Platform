SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58220,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.OrdenInterbancaria',N'U') IS NULL
    THROW 58221,N'Falta la infraestructura interbancaria.',1;
IF OBJECT_ID(N'Transacciones.IntencionInterbancaria',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.IntencionInterbancaria (
        IdIntencion uniqueidentifier NOT NULL PRIMARY KEY,
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        Clave varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdActor int NOT NULL,
        Contenido nvarchar(max) NOT NULL CHECK (ISJSON(Contenido)=1),
        Huella binary(32) NOT NULL,
        RequiereMonetaria bit NOT NULL,
        FechaNegocio date NOT NULL,
        FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        IdOrden bigint NULL,
        IdSolicitudMonetaria bigint NULL,
        CorrelacionOrden uniqueidentifier NULL,
        Reintegro nvarchar(1200) NULL CHECK (Reintegro IS NULL OR ISJSON(Reintegro)=1),
        CONSTRAINT UQ_TIB_Intencion_Clave UNIQUE (IdOrganizacion,IdAgencia,Clave),
        CONSTRAINT FK_TIB_Intencion_Orden FOREIGN KEY(IdOrden,IdOrganizacion,IdAgencia)
            REFERENCES Transacciones.OrdenInterbancaria(IdOrden,IdOrganizacion,IdAgencia),
        CONSTRAINT CK_TIB_Intencion_Orden CHECK (
            (IdOrden IS NULL AND Reintegro IS NULL AND CorrelacionOrden IS NULL AND IdSolicitudMonetaria IS NULL) OR
            (IdOrden IS NOT NULL AND Reintegro IS NOT NULL AND CorrelacionOrden IS NOT NULL AND
                ((RequiereMonetaria=1 AND IdSolicitudMonetaria IS NOT NULL) OR
                 (RequiereMonetaria=0 AND IdSolicitudMonetaria IS NULL))))
    );
    CREATE UNIQUE INDEX UX_TIB_Intencion_Orden ON Transacciones.IntencionInterbancaria(IdOrden) WHERE IdOrden IS NOT NULL;
    CREATE UNIQUE INDEX UX_TIB_Intencion_Solicitud ON Transacciones.IntencionInterbancaria(IdSolicitudMonetaria)
        WHERE IdSolicitudMonetaria IS NOT NULL;
    EXEC(N'CREATE TRIGGER Transacciones.trg_TIB_Intencion_Inmutable ON Transacciones.IntencionInterbancaria
        AFTER UPDATE, DELETE AS BEGIN
        SET NOCOUNT ON;
        IF EXISTS (SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdIntencion=d.IdIntencion
            WHERE i.IdIntencion IS NULL OR d.IdOrden IS NOT NULL)
           OR UPDATE(Contenido) OR UPDATE(Huella) OR UPDATE(Actor) OR UPDATE(IdActor) OR UPDATE(Clave)
           OR UPDATE(IdOrganizacion) OR UPDATE(IdAgencia) OR UPDATE(RequiereMonetaria) OR UPDATE(FechaNegocio)
           OR UPDATE(FechaUtc) OR UPDATE(IdIntencion)
            THROW 58222,N''La intención interbancaria es inmutable.'',1;
        END');
END
ELSE IF ISNULL(COL_LENGTH('Transacciones.IntencionInterbancaria','Huella'),0)<>32
    THROW 58221,N'Esquema de intención incompatible.',1;
COMMIT TRANSACTION;
