SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57539, 'Confirme la base destino para los adjuntos temporales.', 1;
IF OBJECT_ID(N'Clientes.ClienteArchivo', N'U') IS NULL
   OR OBJECT_ID(N'Catalogo.ClaseDocumentoCliente', N'U') IS NULL
    THROW 57539, 'Aplique primero la migracion de archivos de clientes.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Clientes.TramiteAlta', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.TramiteAlta (
        IdTramite uniqueidentifier NOT NULL CONSTRAINT PK_TramiteAlta PRIMARY KEY,
        IdAsesor int NOT NULL,
        IdAgencia char(3) NOT NULL,
        CreadoEn datetime2(7) NOT NULL CONSTRAINT DF_TramiteAlta_CreadoEn DEFAULT SYSUTCDATETIME(),
        ExpiraEn datetime2(7) NOT NULL,
        IdCliente int NULL CONSTRAINT FK_TramiteAlta_Cliente REFERENCES Clientes.Cliente(IdCliente),
        HuellaConfirmacion binary(32) NULL,
        CONSTRAINT CK_TramiteAlta_Vigencia CHECK (ExpiraEn > CreadoEn),
        CONSTRAINT CK_TramiteAlta_Confirmacion CHECK (
            (IdCliente IS NULL AND HuellaConfirmacion IS NULL)
            OR (IdCliente IS NOT NULL AND HuellaConfirmacion IS NOT NULL)
        )
    );
END;

IF OBJECT_ID(N'Clientes.AdjuntoAlta', N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.AdjuntoAlta (
        IdAdjunto uniqueidentifier NOT NULL CONSTRAINT PK_AdjuntoAlta PRIMARY KEY,
        IdTramite uniqueidentifier NOT NULL CONSTRAINT FK_AdjuntoAlta_Tramite
            REFERENCES Clientes.TramiteAlta(IdTramite),
        ClaseDocumento varchar(30) NOT NULL CONSTRAINT FK_AdjuntoAlta_Clase
            REFERENCES Catalogo.ClaseDocumentoCliente(Codigo),
        ClaveAlmacenamiento varchar(200) NOT NULL CONSTRAINT UQ_AdjuntoAlta_Clave UNIQUE,
        NombreOriginal nvarchar(150) NOT NULL,
        TipoContenido varchar(50) NOT NULL,
        TamanoBytes int NOT NULL,
        HashSha256 binary(32) NOT NULL,
        CONSTRAINT CK_AdjuntoAlta_Tipo CHECK (TipoContenido IN ('application/pdf','image/jpeg','image/png')),
        CONSTRAINT CK_AdjuntoAlta_Tamano CHECK (TamanoBytes BETWEEN 1 AND 5242880)
    );
    CREATE INDEX IX_AdjuntoAlta_Tramite ON Clientes.AdjuntoAlta(IdTramite);
END;
COMMIT TRANSACTION;
GO
