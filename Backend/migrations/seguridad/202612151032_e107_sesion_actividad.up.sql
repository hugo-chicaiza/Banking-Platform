IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57917, 'Confirme la base de Seguridad para aplicar E1-07.', 1;
IF OBJECT_ID(N'Seguridad.CK_SesionInvalidada_Motivo', N'C') IS NULL
    THROW 57917, 'Aplique primero 202612151031.', 1;

SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.SesionActividad', N'U') IS NULL
BEGIN
    CREATE TABLE Seguridad.SesionActividad (
        HuellaSesion binary(32) NOT NULL PRIMARY KEY,
        InicioUTC datetime2(7) NOT NULL,
        UltimaActividadUTC datetime2(7) NOT NULL,
        CONSTRAINT CK_SesionActividad_Orden CHECK (UltimaActividadUTC >= InicioUTC)
    );
    CREATE INDEX IX_SesionActividad_InicioUTC ON Seguridad.SesionActividad (InicioUTC);
    ALTER TABLE Seguridad.SesionInvalidada DROP CONSTRAINT CK_SesionInvalidada_Motivo;
    ALTER TABLE Seguridad.SesionInvalidada WITH CHECK ADD CONSTRAINT CK_SesionInvalidada_Motivo
        CHECK (Motivo IN ('Reemplazada', 'Logout', 'Administrador', 'Inactividad', 'Maximo'));
END;
COMMIT TRANSACTION;
