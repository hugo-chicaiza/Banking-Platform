-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58105, N'Confirme CooperativaDB como destino.', 1;
IF COL_LENGTH(N'Contabilidad.CierreDiario',N'IdEntidad') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.security_policies
      WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Contabilidad') AND is_enabled=1)
   OR DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NULL
    THROW 58105, N'Falta el aislamiento de Contabilidad o el rol de aplicación.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Contabilidad.CierreDiarioEtapa',N'U') IS NULL
    BEGIN
        CREATE TABLE Contabilidad.CierreDiarioEtapa (
            IdEntidad smallint NOT NULL CONSTRAINT DF_CierreEtapa_Entidad
                DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
            IdFechaContable int NOT NULL CONSTRAINT FK_CierreEtapa_Fecha
                REFERENCES Contabilidad.FechaContable(IdFechaContable),
            Etapa varchar(40) COLLATE Latin1_General_100_BIN2 NOT NULL,
            UltimaClave bigint NOT NULL CONSTRAINT CK_CierreEtapa_Clave CHECK (UltimaClave>=0),
            Procesados bigint NOT NULL CONSTRAINT CK_CierreEtapa_Procesados CHECK (Procesados>=0),
            Completa bit NOT NULL,
            UltimoAvanceUTC datetime2(7) NOT NULL CONSTRAINT DF_CierreEtapa_Fecha DEFAULT SYSUTCDATETIME(),
            UltimoTraceId varchar(64) NOT NULL,
            CONSTRAINT PK_CierreDiarioEtapa PRIMARY KEY(IdEntidad,IdFechaContable,Etapa)
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Contabilidad',
            @level1type=N'TABLE', @level1name=N'CierreDiarioEtapa';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.CierreDiarioEtapa,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Contabilidad.CierreDiarioEtapa;');
    END;
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Contabilidad')
          AND target_object_id=OBJECT_ID(N'Contabilidad.CierreDiarioEtapa')
          AND predicate_type_desc IN (N'FILTER',N'BLOCK'))<>2
        THROW 58105, N'La etapa no tiene el aislamiento previsto.', 1;
    GRANT SELECT, INSERT, UPDATE ON Contabilidad.CierreDiarioEtapa TO multientidad_aplicacion;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
