-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57960, N'Confirme CooperativaDB como destino del catálogo geográfico.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND major_id=OBJECT_ID(N'Catalogo.Ciudad') AND minor_id=0
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57960, N'Se requiere la clasificación de catálogos comunes de AIS-I02.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Catalogo.Canton', N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.Canton (
            Codigo char(4) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(160) NOT NULL,
            Edicion smallint NOT NULL,
            VigenciaDesde date NOT NULL,
            VigenciaHasta date NULL,
            CONSTRAINT PK_Canton PRIMARY KEY (Codigo, VigenciaDesde),
            CONSTRAINT CK_Canton_Codigo CHECK (Codigo LIKE '[0-9][0-9][0-9][0-9]'
                AND LEFT(Codigo, 2) <> '00' AND RIGHT(Codigo, 2) <> '00'),
            CONSTRAINT CK_Canton_Nombre CHECK (LEN(LTRIM(RTRIM(Nombre))) > 0),
            CONSTRAINT CK_Canton_Edicion CHECK (Edicion BETWEEN 1900 AND 9999),
            CONSTRAINT CK_Canton_Vigencia CHECK (VigenciaHasta >= VigenciaDesde)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
             @level0type=N'SCHEMA', @level0name=N'Catalogo',
             @level1type=N'TABLE', @level1name=N'Canton';
    END;
    IF OBJECT_ID(N'Catalogo.Parroquia', N'U') IS NULL
    BEGIN
        CREATE TABLE Catalogo.Parroquia (
            Codigo char(6) COLLATE Latin1_General_100_BIN2 NOT NULL,
            Nombre nvarchar(160) NOT NULL,
            CodigoCanton char(4) COLLATE Latin1_General_100_BIN2 NOT NULL,
            VigenciaDesdeCanton date NOT NULL,
            VigenciaDesde date NOT NULL,
            VigenciaHasta date NULL,
            CONSTRAINT PK_Parroquia PRIMARY KEY (Codigo, VigenciaDesde),
            CONSTRAINT FK_Parroquia_Canton FOREIGN KEY (CodigoCanton, VigenciaDesdeCanton)
                REFERENCES Catalogo.Canton(Codigo, VigenciaDesde),
            CONSTRAINT CK_Parroquia_Codigo CHECK (Codigo LIKE '[0-9][0-9][0-9][0-9][0-9][0-9]'
                AND CodigoCanton = LEFT(Codigo, 4) AND RIGHT(Codigo, 2) <> '00'),
            CONSTRAINT CK_Parroquia_Nombre CHECK (LEN(LTRIM(RTRIM(Nombre))) > 0),
            CONSTRAINT CK_Parroquia_Vigencia CHECK (VigenciaDesde >= VigenciaDesdeCanton
                AND (VigenciaHasta IS NULL OR VigenciaHasta >= VigenciaDesde))
        );
        CREATE INDEX IX_Parroquia_CantonVigencia
            ON Catalogo.Parroquia (CodigoCanton, VigenciaDesdeCanton, VigenciaDesde)
            INCLUDE (VigenciaHasta, Nombre);
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
             @level0type=N'SCHEMA', @level0name=N'Catalogo',
             @level1type=N'TABLE', @level1name=N'Parroquia';
    END;
    IF (SELECT COUNT(*) FROM sys.extended_properties
        WHERE class=1 AND minor_id=0 AND name=N'multientidad'
          AND CONVERT(nvarchar(30),value)=N'Común'
          AND major_id IN (OBJECT_ID(N'Catalogo.Canton'), OBJECT_ID(N'Catalogo.Parroquia'))) <> 2
        THROW 57961, N'Las dos tablas deben estar clasificadas como catálogos comunes.', 1;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        GRANT SELECT ON OBJECT::Catalogo.Canton TO multientidad_aplicacion;
        GRANT SELECT ON OBJECT::Catalogo.Parroquia TO multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
