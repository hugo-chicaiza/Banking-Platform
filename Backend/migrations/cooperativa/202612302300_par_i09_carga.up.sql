-- multientidad: una-vez
/* PAR-I09.2 (#895) · Anexos cargados de la entidad absorbida, a la espera de confirmar. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Sistema.Absorcion') IS NULL
    THROW 57953, N'Se requiere la migracion de absorcion (PAR-I09.1).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF OBJECT_ID(N'Sistema.AbsorcionCarga', N'U') IS NULL
BEGIN
    CREATE TABLE Sistema.AbsorcionCarga (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AbsorcionCarga_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAbsorcion int NOT NULL,
        Anexo varchar(10) NOT NULL,
        NombreArchivo nvarchar(200) NOT NULL,
        Huella binary(32) NOT NULL,
        Datos nvarchar(max) NOT NULL,
        CargadoPor int NOT NULL,
        CargadoEnUtc datetime2(3) NOT NULL
            CONSTRAINT DF_AbsorcionCarga_Cargado DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_AbsorcionCarga PRIMARY KEY (IdEntidad, IdAbsorcion, Anexo),
        CONSTRAINT FK_AbsorcionCarga_Absorcion FOREIGN KEY (IdEntidad, IdAbsorcion)
            REFERENCES Sistema.Absorcion(IdEntidad, IdAbsorcion),
        CONSTRAINT CK_AbsorcionCarga_Anexo CHECK (Anexo IN ('CLIENTES', 'CUENTAS', 'BALANCE')),
        CONSTRAINT CK_AbsorcionCarga_Datos CHECK (ISJSON(Datos) = 1)
    );

    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Sistema', @level1type=N'TABLE', @level1name=N'AbsorcionCarga';

    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Sistema
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Sistema.AbsorcionCarga,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Sistema.AbsorcionCarga;');

    EXEC(N'GRANT SELECT, INSERT, UPDATE ON Sistema.AbsorcionCarga TO multientidad_aplicacion;');
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
