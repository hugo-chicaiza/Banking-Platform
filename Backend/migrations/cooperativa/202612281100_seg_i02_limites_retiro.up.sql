-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino de SEG-I02.', 1;
IF COL_LENGTH(N'Parametros.LimiteOperacion', N'IdEntidad') IS NULL
   OR NOT EXISTS (
       SELECT 1
       FROM sys.security_predicates AS p
       JOIN sys.security_policies AS s ON s.object_id = p.object_id
       WHERE p.target_object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
         AND p.predicate_type_desc = 'FILTER' AND s.is_enabled = 1
   )
    THROW 57953, N'SEG-I02 requiere aislamiento activo en Parametros.LimiteOperacion.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Parametros.LimiteOperacion', N'IdClienteLimite') IS NULL
BEGIN
    DROP INDEX IF EXISTS UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion;
    DROP INDEX IF EXISTS IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion;
    ALTER TABLE Parametros.LimiteOperacion ALTER COLUMN IdCanal int NULL;
    ALTER TABLE Parametros.LimiteOperacion ADD IdClienteLimite int NULL;

    EXEC(N'
        ALTER TABLE Parametros.LimiteOperacion WITH CHECK
            ADD CONSTRAINT FK_LimiteOperacion_ClienteEntidad
                FOREIGN KEY (IdClienteLimite, IdEntidad)
                REFERENCES Clientes.Cliente(IdCliente, IdEntidad),
                CONSTRAINT CK_LimiteOperacion_AlcanceCompartido CHECK (
                    (IdCanal IS NOT NULL AND IdClienteLimite IS NULL)
                    OR (
                        IdCanal IS NULL AND CodigoTipoTransaccion = ''Retiro''
                        AND GrupoID IS NULL AND IdAgencia IS NULL
                        AND MontoMaximoDiario IS NOT NULL
                        AND MontoMaximoOperacion IS NULL AND MontoRequiereAprobacion IS NULL
                    )
                );
        CREATE UNIQUE INDEX UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion
            (IdEntidad, CodigoTipoTransaccion, IdCanal, GrupoID, IdAgencia, VigenciaDesde)
            WHERE Estado = ''A'' AND IdCanal IS NOT NULL;
        CREATE INDEX IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion
            (CodigoTipoTransaccion, IdCanal, VigenciaDesde)
            INCLUDE (IdEntidad, GrupoID, IdAgencia, VigenciaHasta, MontoRequiereAprobacion,
                     MontoMaximoOperacion, MontoMaximoDiario)
            WHERE Estado = ''A'' AND IdCanal IS NOT NULL;
        CREATE UNIQUE INDEX UX_LimiteOperacion_Compartido ON Parametros.LimiteOperacion
            (IdEntidad, CodigoTipoTransaccion, IdClienteLimite, VigenciaDesde)
            INCLUDE (VigenciaHasta, MontoMaximoDiario, IdCanal)
            WHERE Estado = ''A'' AND IdCanal IS NULL;
    ');
END;
COMMIT TRANSACTION;
