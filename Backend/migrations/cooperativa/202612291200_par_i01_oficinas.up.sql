-- multientidad: una-vez
/* PAR-I01: ficha de la entidad, oficinas, segmento con vigencia y actividades por tipo de
   oficina. Repetible. Las columnas nuevas admiten NULL: no invalidan lo ya registrado.
   Reversion: .down.sql. */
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

IF COL_LENGTH(N'Organizacion.Entidad', N'CodigoInterno') IS NULL
    ALTER TABLE Organizacion.Entidad ADD
        CodigoInterno varchar(20) NULL,
        Direccion nvarchar(250) NULL,
        CodigosControl nvarchar(4000) NULL
            CONSTRAINT CK_Entidad_CodigosControl CHECK (ISJSON(CodigosControl) = 1),
        DatosAdicionales nvarchar(4000) NULL
            CONSTRAINT CK_Entidad_DatosAdicionales CHECK (ISJSON(DatosAdicionales) = 1),
        TipoCooperativa varchar(7) NULL
            CONSTRAINT CK_Entidad_TipoCooperativa CHECK (TipoCooperativa IN ('Abierta','Cerrada')),
        ReferenciaAutorizacionTerceros nvarchar(100) NULL;

IF COL_LENGTH(N'Organizacion.Agencia', N'CodigoSeps') IS NULL
    ALTER TABLE Organizacion.Agencia ADD
        CodigoSeps varchar(20) NULL,
        Responsable nvarchar(150) NULL,
        ResolucionApertura nvarchar(100) NULL,
        FechaInformeAsambleaApertura date NULL,
        PermisoFuncionamiento nvarchar(100) NULL,
        FechaCierre date NULL,
        ResolucionCierre nvarchar(100) NULL,
        FechaAvisoCierre date NULL,
        CierreDispuestoPorControl bit NULL,
        FechaInformeAsambleaCierre date NULL;

-- Tipos de oficina: los dos originales se conservan. 'CNB' es el corresponsal no bancario
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints
               WHERE parent_object_id=OBJECT_ID(N'Organizacion.Agencia')
                 AND name=N'CK_Agencia_Tipo' AND definition LIKE N'%Ventanilla%')
BEGIN
    IF OBJECT_ID(N'Organizacion.CK_Agencia_Tipo', N'C') IS NOT NULL
        ALTER TABLE Organizacion.Agencia DROP CONSTRAINT CK_Agencia_Tipo;
    ALTER TABLE Organizacion.Agencia WITH CHECK ADD CONSTRAINT CK_Agencia_Tipo
        CHECK (TipoAgencia IN ('Matriz','Sucursal','Agencia','Ventanilla','Movil','CNB'));
END;

IF OBJECT_ID(N'Organizacion.ActividadOficina', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.ActividadOficina (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ActividadOficina_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdActividad int IDENTITY NOT NULL,
        TipoAgencia varchar(10) NOT NULL,
        CodigoTransaccion varchar(30) NOT NULL,
        IdProducto int NULL,
        Permitida bit NOT NULL,
        ModificadoPor int NOT NULL,
        CONSTRAINT PK_ActividadOficina PRIMARY KEY (IdEntidad, IdActividad),
        CONSTRAINT CK_ActividadOficina_Tipo
            CHECK (TipoAgencia IN ('Matriz','Sucursal','Agencia','Ventanilla','Movil','CNB')),
        CONSTRAINT FK_ActividadOficina_Transaccion FOREIGN KEY (CodigoTransaccion)
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        CONSTRAINT FK_ActividadOficina_Producto FOREIGN KEY (IdProducto, IdEntidad)
            REFERENCES ProductosFinancieros.Producto(IdProducto, IdEntidad)
    );
    CREATE UNIQUE INDEX UX_ActividadOficina_Combinacion
        ON Organizacion.ActividadOficina(IdEntidad, TipoAgencia, CodigoTransaccion, IdProducto);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'ActividadOficina';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.ActividadOficina,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.ActividadOficina;');
END;

IF OBJECT_ID(N'Organizacion.SegmentoEntidad', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.SegmentoEntidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_SegmentoEntidad_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Anio smallint NOT NULL,
        FechaCorte date NOT NULL,
        ActivosCorte decimal(18,2) NOT NULL,
        Segmento tinyint NOT NULL,
        VigenteDesde date NOT NULL,
        VigenteHasta date NULL,
        RegistradoPor int NOT NULL,
        FechaRegistro datetime2(0) NOT NULL
            CONSTRAINT DF_SegmentoEntidad_Fecha DEFAULT SYSDATETIME(),
        CONSTRAINT PK_SegmentoEntidad PRIMARY KEY (IdEntidad, Anio),
        CONSTRAINT FK_SegmentoEntidad_Entidad FOREIGN KEY (IdEntidad)
            REFERENCES Organizacion.Entidad(IdEntidad),
        CONSTRAINT CK_SegmentoEntidad_Segmento CHECK (Segmento BETWEEN 1 AND 5),
        CONSTRAINT CK_SegmentoEntidad_Activos CHECK (ActivosCorte >= 0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'SegmentoEntidad';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.SegmentoEntidad,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.SegmentoEntidad;');
END;

-- Limites de cada segmento: norma comun a todas las entidades. Se ubica en el segmento
-- cuyos activos superen ActivosDesde (COMF art. 447; JPRFM L1 T2 cap. XXXVI)
IF OBJECT_ID(N'Organizacion.LimiteSegmento', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.LimiteSegmento (
        VigenteDesde date NOT NULL,
        Segmento tinyint NOT NULL,
        ActivosDesde decimal(18,2) NOT NULL,
        CONSTRAINT PK_LimiteSegmento PRIMARY KEY (VigenteDesde, Segmento),
        CONSTRAINT CK_LimiteSegmento_Segmento CHECK (Segmento BETWEEN 1 AND 5)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
        @level0type=N'SCHEMA', @level0name=N'Organizacion',
        @level1type=N'TABLE', @level1name=N'LimiteSegmento';
    -- Cuadro del art. 1, sustituido por la Res. JPRF 74-2023 (RO 363 S, 28/07/2023); sus
    -- valores son los de la Res. 521-2019. Comprobado en la Codificacion del 23/12/2026. El de 80 millones se actualiza cada
    -- año por IPC (COMF art. 447): cada actualización entra como una vigencia nueva
    EXEC(N'INSERT Organizacion.LimiteSegmento (VigenteDesde, Segmento, ActivosDesde)
        VALUES (''20190802'',1,80000000),(''20190802'',2,20000000),(''20190802'',3,5000000),
               (''20190802'',4,1000000),(''20190802'',5,0);');
END;

-- La reasignacion de oficina deja un evento por cuenta: se admite su tipo sin tocar
-- los ya admitidos. CreditoEvento no restringe el tipo.
DECLARE @tipos nvarchar(max) =
    OBJECT_DEFINITION(OBJECT_ID(N'Cuentas.CK_CuentaEvento_Tipo', N'C'));
IF @tipos IS NOT NULL AND @tipos NOT LIKE N'%ReasignacionOficina%'
BEGIN
    ALTER TABLE Cuentas.CuentaEvento DROP CONSTRAINT CK_CuentaEvento_Tipo;
    EXEC(N'ALTER TABLE Cuentas.CuentaEvento WITH CHECK ADD CONSTRAINT CK_CuentaEvento_Tipo
        CHECK (' + @tipos + N' OR TipoEvento = ''ReasignacionOficina'');');
END;

-- Los tipos de asiento los entrega el software (no hay API para crearlos). El concepto,
-- la cuenta puente y la plantilla los da de alta contabilidad.
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK,HOLDLOCK)
               WHERE Codigo='ORG_TRASPASO_OFICINA')
    EXEC(N'INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado,Modulo)
        VALUES (''ORG_TRASPASO_OFICINA'',N''Traspaso de saldos entre oficinas'',
                N''Traspaso de saldos entre oficinas'',0,''A'',''Cuentas'');');

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE object_id=OBJECT_ID(N'Aislamiento.Entidad_Organizacion') AND operation IS NULL
      AND target_object_id IN (OBJECT_ID(N'Organizacion.ActividadOficina'),
                               OBJECT_ID(N'Organizacion.SegmentoEntidad'))
      AND predicate_type_desc IN ('FILTER','BLOCK')) <> 4
    THROW 57991, N'Falta el aislamiento de las tablas de PAR-I01.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    GRANT SELECT, INSERT, UPDATE, DELETE ON OBJECT::Organizacion.ActividadOficina
        TO multientidad_aplicacion;
    GRANT SELECT, INSERT, UPDATE ON OBJECT::Organizacion.SegmentoEntidad
        TO multientidad_aplicacion;
    GRANT SELECT ON OBJECT::Organizacion.LimiteSegmento TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
