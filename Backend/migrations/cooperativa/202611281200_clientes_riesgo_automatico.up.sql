/* E5-06: evaluación de riesgo automática y sin reintentos.
   - RiesgoClienteAntecedente: todos los antecedentes marcados en una evaluación
     (RiesgoCliente.IdTipoAntecedente conserva el más grave, para lo que ya lo lee).
   - RiesgoReevaluacion: aperturas que un SUPERVISOR o ADMIN autorizó (cola E0-08).
   - RiesgoEvaluacionIntento: cada evaluación enviada consume la primera vez o una
     apertura; los índices únicos impiden probar combinaciones hasta aprobar. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57509, 'Falta confirmar la base destino de E5-06 (riesgo automático).', 1;

BEGIN TRANSACTION;
IF OBJECT_ID('Clientes.RiesgoClienteAntecedente') IS NULL
    CREATE TABLE Clientes.RiesgoClienteAntecedente (
        IdEvaluacion      int NOT NULL
            CONSTRAINT FK_RiesgoClienteAntecedente_Evaluacion REFERENCES Clientes.RiesgoCliente (IdEvaluacion),
        IdTipoAntecedente int NOT NULL
            CONSTRAINT FK_RiesgoClienteAntecedente_Tipo REFERENCES Catalogo.TipoAntecedente (IdTipoAntecedente),
        CONSTRAINT PK_RiesgoClienteAntecedente PRIMARY KEY (IdEvaluacion, IdTipoAntecedente)
    );

IF OBJECT_ID('Clientes.RiesgoReevaluacion') IS NULL
    CREATE TABLE Clientes.RiesgoReevaluacion (
        IdApertura    int IDENTITY(1,1) NOT NULL CONSTRAINT PK_RiesgoReevaluacion PRIMARY KEY,
        IdCliente     int NOT NULL
            CONSTRAINT FK_RiesgoReevaluacion_Cliente REFERENCES Clientes.Cliente (IdCliente),
        Motivo        nvarchar(300) NOT NULL,
        SolicitadoPor int NOT NULL,
        IdSolicitud   bigint NOT NULL CONSTRAINT UQ_RiesgoReevaluacion_Solicitud UNIQUE,
        FechaApertura datetime2 NOT NULL CONSTRAINT DF_RiesgoReevaluacion_Fecha DEFAULT (SYSUTCDATETIME())
    );

IF OBJECT_ID('Clientes.RiesgoEvaluacionIntento') IS NULL
    CREATE TABLE Clientes.RiesgoEvaluacionIntento (
        IdIntento     int IDENTITY(1,1) NOT NULL CONSTRAINT PK_RiesgoEvaluacionIntento PRIMARY KEY,
        IdCliente     int NOT NULL
            CONSTRAINT FK_RiesgoEvaluacionIntento_Cliente REFERENCES Clientes.Cliente (IdCliente),
        IdApertura    int NULL
            CONSTRAINT FK_RiesgoEvaluacionIntento_Apertura REFERENCES Clientes.RiesgoReevaluacion (IdApertura),
        Evaluador     int NULL,
        FechaIntento  datetime2 NOT NULL CONSTRAINT DF_RiesgoEvaluacionIntento_Fecha DEFAULT (SYSUTCDATETIME()),
        IdEvaluacion  int NULL
            CONSTRAINT FK_RiesgoEvaluacionIntento_Evaluacion REFERENCES Clientes.RiesgoCliente (IdEvaluacion),
        IdSolicitud   bigint NULL
    );

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_RiesgoEvaluacionIntento_Primera'
               AND object_id = OBJECT_ID('Clientes.RiesgoEvaluacionIntento'))
    CREATE UNIQUE INDEX UX_RiesgoEvaluacionIntento_Primera
        ON Clientes.RiesgoEvaluacionIntento (IdCliente) WHERE IdApertura IS NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_RiesgoEvaluacionIntento_Apertura'
               AND object_id = OBJECT_ID('Clientes.RiesgoEvaluacionIntento'))
    CREATE UNIQUE INDEX UX_RiesgoEvaluacionIntento_Apertura
        ON Clientes.RiesgoEvaluacionIntento (IdApertura) WHERE IdApertura IS NOT NULL;

/* Las evaluaciones anteriores cuentan como la primera: reevaluar exige una apertura. */
EXEC sys.sp_executesql N'
    INSERT Clientes.RiesgoEvaluacionIntento (IdCliente, IdApertura, Evaluador, FechaIntento, IdEvaluacion)
    SELECT r.IdCliente, NULL, r.Evaluador, r.FechaEvaluacion, r.IdEvaluacion
    FROM Clientes.RiesgoCliente AS r
    WHERE r.IdEvaluacion = (SELECT MIN(x.IdEvaluacion) FROM Clientes.RiesgoCliente AS x
                            WHERE x.IdCliente = r.IdCliente)
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoEvaluacionIntento AS i
                      WHERE i.IdCliente = r.IdCliente AND i.IdApertura IS NULL);
    INSERT Clientes.RiesgoClienteAntecedente (IdEvaluacion, IdTipoAntecedente)
    SELECT r.IdEvaluacion, r.IdTipoAntecedente
    FROM Clientes.RiesgoCliente AS r
    WHERE r.TieneAntecedentes = 1 AND r.IdTipoAntecedente IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoClienteAntecedente AS a
                      WHERE a.IdEvaluacion = r.IdEvaluacion);';
COMMIT TRANSACTION;
