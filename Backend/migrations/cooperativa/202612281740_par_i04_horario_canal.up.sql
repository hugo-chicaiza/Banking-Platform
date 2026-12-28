-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 57980, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.extended_properties
    WHERE class=1 AND minor_id=0 AND major_id=OBJECT_ID(N'Canal.Canal')
      AND name=N'multientidad' AND CONVERT(nvarchar(30),value)=N'Común'
)
    THROW 57980, N'El catálogo declarado Común Canal.Canal es un requisito.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Canal') AND is_enabled=1)
    THROW 57980, N'Se requiere la política activa de Canal.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Canal.HorarioAtencion',N'U') IS NULL
    BEGIN
        CREATE TABLE Canal.HorarioAtencion (
            IdEntidad smallint NOT NULL CONSTRAINT DF_HorarioAtencion_IdEntidad
                DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
            IdCanal int NOT NULL,
            DiaISO tinyint NOT NULL,
            AbreMinuto smallint NULL,
            CierraMinuto smallint NULL,
            CONSTRAINT PK_HorarioAtencion PRIMARY KEY (IdEntidad,IdCanal,DiaISO),
            CONSTRAINT FK_HorarioAtencion_Canal FOREIGN KEY (IdCanal) REFERENCES Canal.Canal(IdCanal),
            CONSTRAINT CK_HorarioAtencion_Dia CHECK (DiaISO BETWEEN 1 AND 7),
            CONSTRAINT CK_HorarioAtencion_Intervalo CHECK (
                (AbreMinuto IS NULL AND CierraMinuto IS NULL) OR
                (AbreMinuto IS NOT NULL AND CierraMinuto IS NOT NULL AND
                 AbreMinuto>=0 AND CierraMinuto<=1440 AND AbreMinuto<CierraMinuto)
            )
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Canal',
            @level1type=N'TABLE', @level1name=N'HorarioAtencion';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Canal
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Canal.HorarioAtencion,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Canal.HorarioAtencion;');
    END;
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Canal')
          AND target_object_id=OBJECT_ID(N'Canal.HorarioAtencion') AND operation IS NULL
          AND predicate_type_desc IN ('FILTER','BLOCK'))<>2
        THROW 57981, N'Falta el aislamiento de HorarioAtencion.', 1;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    BEGIN
        GRANT SELECT, INSERT ON OBJECT::Canal.HorarioAtencion TO multientidad_aplicacion;
        GRANT UPDATE ON OBJECT::Canal.HorarioAtencion (AbreMinuto,CierraMinuto) TO multientidad_aplicacion;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
