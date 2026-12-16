IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57917, 'Confirme la base de Seguridad para aplicar E1-07.', 1;
IF SCHEMA_ID(N'Seguridad') IS NULL
    THROW 57917, 'No se encontro el esquema Seguridad.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57917, 'Falta el catalogo de eventos de auditoria.', 1;

SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.SesionInvalidada', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.SesionInvalidada (
        HuellaSesion binary(32) NOT NULL PRIMARY KEY,
        Motivo varchar(12) NOT NULL CHECK (Motivo IN ('Reemplazada', 'Logout')),
        ExpiraUTC datetime2(7) NOT NULL
    );
    CREATE INDEX IX_SesionInvalidada_ExpiraUTC
        ON Seguridad.SesionInvalidada (ExpiraUTC);
END;
IF NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoEvento = 'SEG_SESION_CERRADA'
)
    INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
    VALUES ('SEG_SESION_CERRADA', 'seguridad', 'Seguridad', 1);
COMMIT TRANSACTION;
