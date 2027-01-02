-- multientidad: una-vez
/* PAR-I04 (#872): tipos de transaccion propios de cada cooperativa. Cada uno nace de
   Deposito o Retiro del catalogo comun, que no se modifica; aqui van su nombre, su
   estado, sus canales y sus subproductos. Repetible. No se siembran datos: cada entidad
   registra los suyos. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58720, N'Confirme CooperativaDB como destino.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Transacciones') AND is_enabled=1)
    THROW 58721, N'Se requiere la politica de aislamiento activa de Transacciones.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Transacciones.TipoTransaccionEntidad',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TipoTransaccionEntidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_TipoTransaccionEntidad_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        Codigo varchar(30) NOT NULL,
        Nombre nvarchar(80) NOT NULL,
        CodigoTipoBase varchar(30) NOT NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_TipoTransaccionEntidad_Estado DEFAULT ('A'),
        Version int NOT NULL CONSTRAINT DF_TipoTransaccionEntidad_Version DEFAULT (1),
        FechaCreacionUTC datetime2(0) NOT NULL
            CONSTRAINT DF_TipoTransaccionEntidad_Creacion DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_TipoTransaccionEntidad PRIMARY KEY (IdEntidad,Codigo),
        CONSTRAINT UQ_TipoTransaccionEntidad_Nombre UNIQUE (IdEntidad,Nombre),
        CONSTRAINT FK_TipoTransaccionEntidad_Base FOREIGN KEY (CodigoTipoBase)
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        CONSTRAINT CK_TipoTransaccionEntidad_Base CHECK (CodigoTipoBase IN ('Deposito','Retiro')),
        CONSTRAINT CK_TipoTransaccionEntidad_Estado CHECK (Estado IN ('A','I')),
        CONSTRAINT CK_TipoTransaccionEntidad_Nombre CHECK (LEN(Nombre)>0),
        CONSTRAINT CK_TipoTransaccionEntidad_Version CHECK (Version>0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'TipoTransaccionEntidad';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.TipoTransaccionEntidad,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.TipoTransaccionEntidad;');
END;

IF OBJECT_ID(N'Transacciones.TipoTransaccionEntidadCanal',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TipoTransaccionEntidadCanal (
        IdEntidad smallint NOT NULL CONSTRAINT DF_TipoTransaccionEntidadCanal_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        Codigo varchar(30) NOT NULL,
        IdCanal int NOT NULL,
        CONSTRAINT PK_TipoTransaccionEntidadCanal PRIMARY KEY (IdEntidad,Codigo,IdCanal),
        CONSTRAINT FK_TipoTransaccionEntidadCanal_Tipo FOREIGN KEY (IdEntidad,Codigo)
            REFERENCES Transacciones.TipoTransaccionEntidad(IdEntidad,Codigo),
        CONSTRAINT FK_TipoTransaccionEntidadCanal_Canal FOREIGN KEY (IdCanal)
            REFERENCES Canal.Canal(IdCanal)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'TipoTransaccionEntidadCanal';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.TipoTransaccionEntidadCanal,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.TipoTransaccionEntidadCanal;');
END;

-- Sin filas para un tipo, admite cualquier subproducto.
IF OBJECT_ID(N'Transacciones.TipoTransaccionEntidadSubProducto',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TipoTransaccionEntidadSubProducto (
        IdEntidad smallint NOT NULL CONSTRAINT DF_TipoTransaccionEntidadSubProducto_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        Codigo varchar(30) NOT NULL,
        IdSubProducto int NOT NULL,
        CONSTRAINT PK_TipoTransaccionEntidadSubProducto
            PRIMARY KEY (IdEntidad,Codigo,IdSubProducto),
        CONSTRAINT FK_TipoTransaccionEntidadSubProducto_Tipo FOREIGN KEY (IdEntidad,Codigo)
            REFERENCES Transacciones.TipoTransaccionEntidad(IdEntidad,Codigo),
        CONSTRAINT FK_TipoTransaccionEntidadSubProducto_SubProducto
            FOREIGN KEY (IdEntidad,IdSubProducto)
            REFERENCES ProductosFinancieros.SubProducto(IdEntidad,IdSubProducto)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'TipoTransaccionEntidadSubProducto';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.TipoTransaccionEntidadSubProducto,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.TipoTransaccionEntidadSubProducto;');
END;

-- Con que tipo propio se hizo cada transaccion. El nombre se guarda como estaba ese dia:
-- una reimpresion no cambia aunque despues se renombre el tipo.
IF OBJECT_ID(N'Transacciones.TransaccionTipoEntidad',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TransaccionTipoEntidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_TransaccionTipoEntidad_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdTransaccion bigint NOT NULL,
        Codigo varchar(30) NOT NULL,
        Nombre nvarchar(80) NOT NULL,
        CONSTRAINT PK_TransaccionTipoEntidad PRIMARY KEY (IdEntidad,IdTransaccion),
        CONSTRAINT FK_TransaccionTipoEntidad_Transaccion FOREIGN KEY (IdEntidad,IdTransaccion)
            REFERENCES Transacciones.Transaccion(IdEntidad,IdTransaccion),
        CONSTRAINT FK_TransaccionTipoEntidad_Tipo FOREIGN KEY (IdEntidad,Codigo)
            REFERENCES Transacciones.TipoTransaccionEntidad(IdEntidad,Codigo)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'TransaccionTipoEntidad';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.TransaccionTipoEntidad,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.TransaccionTipoEntidad;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Transacciones') AND operation IS NULL
      AND predicate_type_desc IN ('FILTER','BLOCK')
      AND target_object_id IN (
          OBJECT_ID(N'Transacciones.TipoTransaccionEntidad'),
          OBJECT_ID(N'Transacciones.TipoTransaccionEntidadCanal'),
          OBJECT_ID(N'Transacciones.TipoTransaccionEntidadSubProducto'),
          OBJECT_ID(N'Transacciones.TransaccionTipoEntidad')))<>8
    THROW 58722, N'Falta el aislamiento de los tipos propios.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT ON OBJECT::Transacciones.TipoTransaccionEntidad TO multientidad_aplicacion;
    -- El codigo y el tipo base no se editan: las transacciones hechas dependen de ellos.
    GRANT UPDATE ON OBJECT::Transacciones.TipoTransaccionEntidad (Nombre,Estado,Version)
        TO multientidad_aplicacion;
    GRANT SELECT, INSERT, DELETE ON OBJECT::Transacciones.TipoTransaccionEntidadCanal
        TO multientidad_aplicacion;
    GRANT SELECT, INSERT, DELETE ON OBJECT::Transacciones.TipoTransaccionEntidadSubProducto
        TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Transacciones.TransaccionTipoEntidad TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
