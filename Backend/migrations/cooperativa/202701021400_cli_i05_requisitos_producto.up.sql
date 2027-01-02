-- multientidad: una-vez
/* CLI-I05 (#947): lo que cada cooperativa exige para dar cada subproducto, y las excepciones
   con fecha de fin. Repetible. No se siembran datos: sin requisitos registrados, las
   aperturas siguen igual que antes. Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58730, N'Confirme CooperativaDB como destino.', 1;
IF (SELECT COUNT(*) FROM sys.security_policies
    WHERE object_id IN (OBJECT_ID(N'Aislamiento.Entidad_Clientes'),
                        OBJECT_ID(N'Aislamiento.Entidad_ProductosFinancieros'))
      AND is_enabled=1)<>2
    THROW 58731, N'Se requiere la politica de aislamiento activa de Clientes y de Productos.', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'ProductosFinancieros.SubProductoRequisito',N'U') IS NULL
BEGIN
    -- Un documento se guarda como DOCUMENTO:<clase>; los demas codigos son fijos.
    CREATE TABLE ProductosFinancieros.SubProductoRequisito (
        IdEntidad smallint NOT NULL CONSTRAINT DF_SubProductoRequisito_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdSubProducto int NOT NULL,
        Codigo varchar(40) NOT NULL,
        ClaseDocumento varchar(30) NULL,
        AntiguedadMaximaDias smallint NULL,
        TipoCliente varchar(10) NOT NULL,
        CONSTRAINT PK_SubProductoRequisito PRIMARY KEY (IdEntidad,IdSubProducto,Codigo),
        CONSTRAINT FK_SubProductoRequisito_SubProducto FOREIGN KEY (IdEntidad,IdSubProducto)
            REFERENCES ProductosFinancieros.SubProducto(IdEntidad,IdSubProducto),
        CONSTRAINT FK_SubProductoRequisito_Clase FOREIGN KEY (ClaseDocumento)
            REFERENCES Catalogo.ClaseDocumentoCliente(Codigo),
        CONSTRAINT CK_SubProductoRequisito_Codigo CHECK (
            (ClaseDocumento IS NULL AND Codigo IN ('DOMICILIO','ACTIVIDAD_ECONOMICA',
                'SITUACION_FINANCIERA','CORREO_VERIFICADO','IDENTIDAD_VERIFICADA'))
            OR (ClaseDocumento IS NOT NULL AND Codigo='DOCUMENTO:'+ClaseDocumento)),
        CONSTRAINT CK_SubProductoRequisito_Antiguedad CHECK (AntiguedadMaximaDias IS NULL
            OR (ClaseDocumento IS NOT NULL AND AntiguedadMaximaDias BETWEEN 1 AND 3650)),
        CONSTRAINT CK_SubProductoRequisito_Tipo CHECK (TipoCliente IN ('Ambos','Natural','Juridico'))
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'ProductosFinancieros',
        @level1type=N'TABLE', @level1name=N'SubProductoRequisito';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_ProductosFinancieros
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON ProductosFinancieros.SubProductoRequisito,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON ProductosFinancieros.SubProductoRequisito;');
END;

-- Una sola por cliente y requisito: el plazo corre una vez y no se encadena.
IF OBJECT_ID(N'Clientes.ExcepcionRequisito',N'U') IS NULL
BEGIN
    CREATE TABLE Clientes.ExcepcionRequisito (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ExcepcionRequisito_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL,
        Codigo varchar(40) NOT NULL,
        Desde date NOT NULL,
        Hasta date NOT NULL,
        Motivo nvarchar(250) NOT NULL,
        IdSolicitud bigint NOT NULL,
        SolicitadoPor int NOT NULL,
        AprobadoPor int NOT NULL,
        FechaUTC datetime2(3) NOT NULL
            CONSTRAINT DF_ExcepcionRequisito_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ExcepcionRequisito PRIMARY KEY (IdEntidad,IdCliente,Codigo),
        CONSTRAINT FK_ExcepcionRequisito_Cliente FOREIGN KEY (IdEntidad,IdCliente)
            REFERENCES Clientes.Cliente(IdEntidad,IdCliente),
        CONSTRAINT CK_ExcepcionRequisito_Codigo CHECK (
            Codigo IN ('CORREO_VERIFICADO','IDENTIDAD_VERIFICADA') OR Codigo LIKE 'DOCUMENTO:_%'),
        CONSTRAINT CK_ExcepcionRequisito_Fechas CHECK (Hasta>=Desde),
        CONSTRAINT CK_ExcepcionRequisito_Motivo CHECK (LEN(Motivo)>0),
        CONSTRAINT CK_ExcepcionRequisito_Personas CHECK (AprobadoPor<>SolicitadoPor)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Clientes',
        @level1type=N'TABLE', @level1name=N'ExcepcionRequisito';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.ExcepcionRequisito,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.ExcepcionRequisito;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK')
      AND (object_id=OBJECT_ID(N'Aislamiento.Entidad_ProductosFinancieros')
           AND target_object_id=OBJECT_ID(N'ProductosFinancieros.SubProductoRequisito')
        OR object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes')
           AND target_object_id=OBJECT_ID(N'Clientes.ExcepcionRequisito')))<>4
    THROW 58732, N'Falta el aislamiento de los requisitos por producto.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, DELETE ON OBJECT::ProductosFinancieros.SubProductoRequisito
        TO multientidad_aplicacion;
    -- Una excepcion aprobada no se edita ni se borra.
    GRANT SELECT, INSERT ON OBJECT::Clientes.ExcepcionRequisito TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
