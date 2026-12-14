SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58220, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.InterbancariaResultado', N'U') IS NULL
BEGIN
    CREATE UNIQUE INDEX UX_TIB_Lote_CorteSalida ON Transacciones.LoteInterbancario
        (IdOrganizacion,IdAgencia,FechaCorte) WHERE Sentido='S';
    CREATE TABLE Catalogo.InterbancariaMotivoRechazo (
        Codigo varchar(30) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Descripcion nvarchar(150) NOT NULL,
        Activo bit NOT NULL DEFAULT 1
    );
    CREATE TABLE Transacciones.InterbancariaResultado (
        IdOrden bigint PRIMARY KEY,
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL,
        Clave varchar(80) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Resultado varchar(12) NOT NULL CHECK (Resultado IN ('Confirmada','Rechazada')),
        Referencia varchar(80) COLLATE Latin1_General_100_BIN2 NULL,
        Motivo varchar(30) COLLATE Latin1_General_100_BIN2 NULL REFERENCES Catalogo.InterbancariaMotivoRechazo(Codigo),
        Actor varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdActor int NOT NULL,
        Correlacion uniqueidentifier NOT NULL UNIQUE,
        Estado varchar(10) NOT NULL DEFAULT 'Pendiente' CHECK (Estado IN ('Pendiente','Revision','Hecho')),
        Intentos int NOT NULL DEFAULT 0 CHECK (Intentos>=0),
        ProximaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        UltimoError varchar(40) NULL,
        CONSTRAINT FK_TIB_Resultado_Orden FOREIGN KEY (IdOrden,IdOrganizacion,IdAgencia)
            REFERENCES Transacciones.OrdenInterbancaria(IdOrden,IdOrganizacion,IdAgencia),
        CONSTRAINT CK_TIB_Resultado_Datos CHECK (
            (Resultado='Confirmada' AND Referencia IS NOT NULL AND Motivo IS NULL)
            OR (Resultado='Rechazada' AND Referencia IS NULL AND Motivo IS NOT NULL))
    );
    CREATE INDEX IX_TIB_Resultado_Cola ON Transacciones.InterbancariaResultado
        (IdOrganizacion,Estado,ProximaUtc,IdOrden);
    CREATE TABLE Transacciones.InterbancariaAuxiliar (
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        IdCuentaContable int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        VigenciaDesde date NOT NULL,
        PRIMARY KEY (IdOrganizacion,IdAgencia),
        UNIQUE (IdAgencia,IdCuentaContable)
    );
    CREATE TABLE Transacciones.InterbancariaConciliacion (
        IdConciliacion bigint IDENTITY PRIMARY KEY,
        IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        IdAgencia char(3) NOT NULL REFERENCES Organizacion.Agencia(IdAgencia),
        IdFechaContable int NOT NULL REFERENCES Contabilidad.FechaContable(IdFechaContable),
        IdCuentaContable int NOT NULL REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
        Cantidad bigint NOT NULL,
        TotalOrdenes decimal(28,2) NOT NULL,
        TotalAuxiliar decimal(28,2) NOT NULL,
        Diferencia AS (TotalAuxiliar-TotalOrdenes) PERSISTED,
        FechaUtc datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME(),
        UNIQUE(IdOrganizacion,IdAgencia,IdFechaContable)
    );
    CREATE UNIQUE INDEX UX_TIB_Evento_Recordatorio ON Transacciones.InterbancariaEvento
        (IdOrganizacion,IdAgencia,IdObjetivo,IdFechaContable)
        WHERE TipoObjetivo='ORDEN' AND Evento='TIB_RECORDATORIO_NO_ENVIADAS';
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible,AdmiteAgencia)
    VALUES ('TIB_HORA_CORTE','Interbancarias',N'Horarios salientes HH:mm de Ecuador continental','Lista',1,1),
           ('TIB_COMISION_DEVUELVE_EN_RECHAZO','Interbancarias',N'Devolución de comisión histórica en un rechazo','Booleano',1,1);
END;
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Lote_Salida_Inmutable ON Transacciones.LoteInterbancario
AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted WHERE Sentido=''S'')
        THROW 58221,N''El lote saliente es inmutable.'',1;
END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Orden_Vinculo_Inmutable ON Transacciones.OrdenInterbancaria
AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdOrden=d.IdOrden
              WHERE d.IdLote IS NOT NULL AND
              (i.IdLote IS NULL OR i.IdLote<>d.IdLote OR i.Principal<>d.Principal
               OR i.IdInstitucion<>d.IdInstitucion OR i.CuentaDestino<>d.CuentaDestino
               OR i.TipoCuentaDestino<>d.TipoCuentaDestino OR i.DocumentoBeneficiario<>d.DocumentoBeneficiario
               OR i.TipoDocumentoBeneficiario<>d.TipoDocumentoBeneficiario
               OR i.NombreBeneficiario<>d.NombreBeneficiario OR i.Concepto<>d.Concepto))
        THROW 58222,N''Una orden ya incorporada no admite cambios en su envío.'',1;
END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Conciliacion_Inmutable ON Transacciones.InterbancariaConciliacion
AFTER UPDATE, DELETE AS
BEGIN
    IF EXISTS(SELECT 1 FROM deleted)
        THROW 58223,N''La evidencia de conciliación es inmutable.'',1;
END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Resultado_Decision_Inmutable ON Transacciones.InterbancariaResultado
AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdOrden=d.IdOrden
        WHERE i.IdOrden IS NULL OR i.IdOrganizacion<>d.IdOrganizacion OR i.IdAgencia<>d.IdAgencia
          OR i.Clave<>d.Clave OR i.Resultado<>d.Resultado OR i.Actor<>d.Actor
          OR i.IdActor<>d.IdActor OR i.Correlacion<>d.Correlacion
          OR ISNULL(i.Referencia,'''')<>ISNULL(d.Referencia,'''')
          OR ISNULL(i.Motivo,'''')<>ISNULL(d.Motivo,'''')
          OR (d.Estado=''Hecho'' AND i.Estado<>''Hecho''))
        THROW 58225,N''El resultado registrado para una orden es inmutable.'',1;
END');
COMMIT TRANSACTION;
