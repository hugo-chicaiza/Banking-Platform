-- multientidad: una-vez
/* PAR-I01: operaciones autorizadas o suspendidas por segmento. Repetible. Sin filas no
   se restringe nada; no se siembran valores. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND is_enabled=1)
    THROW 57990, N'Se requiere la politica de aislamiento activa de Organizacion.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Organizacion.AutorizacionOperacion', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.AutorizacionOperacion (
        IdEntidad smallint NOT NULL CONSTRAINT DF_AutorizacionOperacion_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdAutorizacion int IDENTITY NOT NULL,
        Segmento tinyint NOT NULL,
        CodigoTransaccion varchar(30) NOT NULL,
        Permitida bit NOT NULL,
        VigenteDesde date NOT NULL,
        Motivo nvarchar(300) NOT NULL,
        RegistradoPor int NOT NULL,
        FechaRegistro datetime2(0) NOT NULL
            CONSTRAINT DF_AutorizacionOperacion_Fecha DEFAULT SYSDATETIME(),
        CONSTRAINT PK_AutorizacionOperacion PRIMARY KEY (IdEntidad, IdAutorizacion),
        CONSTRAINT CK_AutorizacionOperacion_Segmento CHECK (Segmento BETWEEN 1 AND 5),
        CONSTRAINT FK_AutorizacionOperacion_Transaccion FOREIGN KEY (CodigoTransaccion)
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo)
    );
    CREATE INDEX IX_AutorizacionOperacion_Vigente ON Organizacion.AutorizacionOperacion
        (IdEntidad, Segmento, CodigoTransaccion, VigenteDesde);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'AutorizacionOperacion';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.AutorizacionOperacion,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.AutorizacionOperacion;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND operation IS NULL
      AND target_object_id=OBJECT_ID(N'Organizacion.AutorizacionOperacion')
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
    THROW 57991, N'Falta el aislamiento de AutorizacionOperacion.', 1;

-- Solo se agrega: una suspension o autorizacion es una fila nueva
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    GRANT SELECT, INSERT ON OBJECT::Organizacion.AutorizacionOperacion
        TO multientidad_aplicacion;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
