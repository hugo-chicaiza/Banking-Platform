-- multientidad: una-vez
/* NOT-I03.1 (#844) · Avisos que van al correo o celular que un cambio reemplazó. Solo se guarda el
   identificador del historial del cliente: el contacto no se copia. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Notificaciones.Envio', N'U') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.security_policies
                  WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones'))
    THROW 57953, N'Faltan los envios de avisos (NOT-I01).', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Notificaciones.EnvioContactoAnterior', N'U') IS NULL
BEGIN
    CREATE TABLE Notificaciones.EnvioContactoAnterior (
        IdEntidad smallint NOT NULL CONSTRAINT DF_EnvioContactoAnterior_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdEnvio bigint NOT NULL,
        IdHistorial bigint NOT NULL, -- Clientes.ClientesHis
        CONSTRAINT PK_EnvioContactoAnterior PRIMARY KEY (IdEntidad, IdEnvio),
        CONSTRAINT FK_EnvioContactoAnterior_Envio FOREIGN KEY (IdEntidad, IdEnvio)
            REFERENCES Notificaciones.Envio(IdEntidad, IdEnvio)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Notificaciones',
        @level1type=N'TABLE', @level1name=N'EnvioContactoAnterior';
END;

IF OBJECT_ID(N'Notificaciones.trg_EnvioContactoAnterior_Inmutable', N'TR') IS NULL
EXEC(N'
CREATE TRIGGER Notificaciones.trg_EnvioContactoAnterior_Inmutable
ON Notificaciones.EnvioContactoAnterior
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 57952, ''El destino de un aviso no se modifica ni se elimina.'', 1;
END;
');

IF NOT EXISTS (SELECT 1 FROM sys.security_predicates
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones')
                 AND target_object_id = OBJECT_ID(N'Notificaciones.EnvioContactoAnterior'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Notificaciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Notificaciones.EnvioContactoAnterior,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Notificaciones.EnvioContactoAnterior;');
IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Notificaciones') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')
      AND target_object_id = OBJECT_ID(N'Notificaciones.EnvioContactoAnterior')) <> 2
    THROW 57954, N'Falta aislamiento de notificaciones.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC(N'GRANT SELECT, INSERT ON Notificaciones.EnvioContactoAnterior TO multientidad_aplicacion;');
COMMIT TRANSACTION;
