/* Atajos personalizados de la pantalla de inicio por usuario (SeguridadDB). Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57943,'Falta confirmar la base destino de atajos de inicio.',1;
IF DB_NAME()<>N'SeguridadDB'
 THROW 57943,'La migracion requiere SeguridadDB.',1;
IF OBJECT_ID(N'Organizacion.Usuarios',N'U') IS NULL
 THROW 57943,'Falta la dependencia Organizacion.Usuarios.',1;
BEGIN TRANSACTION;
BEGIN TRY
    IF OBJECT_ID(N'Organizacion.UsuarioAtajoInicio',N'U') IS NULL
    BEGIN
        CREATE TABLE Organizacion.UsuarioAtajoInicio (
            UsuarioID int NOT NULL,
            ClaveAtajo varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Orden int NOT NULL,
            CONSTRAINT PK_UsuarioAtajoInicio PRIMARY KEY (UsuarioID, ClaveAtajo),
            CONSTRAINT UQ_UsuarioAtajoInicio_Orden UNIQUE (UsuarioID, Orden),
            CONSTRAINT FK_UsuarioAtajoInicio_Usuario FOREIGN KEY (UsuarioID) REFERENCES Organizacion.Usuarios(UsuarioID),
            CONSTRAINT CK_UsuarioAtajoInicio_Clave CHECK (LEN(ClaveAtajo) BETWEEN 1 AND 40 AND ClaveAtajo NOT LIKE '%[^a-z0-9_-]%'),
            CONSTRAINT CK_UsuarioAtajoInicio_Orden CHECK (Orden >= 1 AND Orden <= 12)
        );
    END
    ELSE
    BEGIN
        IF COL_LENGTH('Organizacion.UsuarioAtajoInicio','UsuarioID')<>4
           OR COL_LENGTH('Organizacion.UsuarioAtajoInicio','ClaveAtajo')<>40
           OR COL_LENGTH('Organizacion.UsuarioAtajoInicio','Orden')<>4
            THROW 57943,'Tabla Organizacion.UsuarioAtajoInicio incompatible: revisar manualmente.',1;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
