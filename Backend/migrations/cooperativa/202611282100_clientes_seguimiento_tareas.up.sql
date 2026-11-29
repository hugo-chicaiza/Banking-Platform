SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57790,'Confirme la base cooperativa.',1;

BEGIN TRANSACTION;
IF OBJECT_ID('Clientes.SeguimientoTarea','U') IS NULL
    CREATE TABLE Clientes.SeguimientoTarea (
        Evento varchar(40) NOT NULL,
        IdReferencia bigint NOT NULL,
        FechaHito date NOT NULL,
        IdCliente int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
        FechaRegistro datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_SeguimientoTarea PRIMARY KEY (Evento,IdReferencia,FechaHito)
    );

IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK,HOLDLOCK) WHERE Clave='CLI_RIESGO_AVISO_DIAS')
    INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible,AdmiteAgencia)
    VALUES ('CLI_RIESGO_AVISO_DIAS','Clientes',N'Días para avisar del vencimiento de una evaluación',
            'Entero',N'días',0,365,0,0);
IF EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave='CLI_RIESGO_AVISO_DIAS'
           AND (TipoDato<>'Entero' OR AdmiteAgencia<>0))
    THROW 57790,'El parametro de aviso existente no es compatible.',1;
INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde,CreadoPor)
SELECT p.IdParametro,'30','20200101',NULL FROM Parametros.Parametro p
WHERE p.Clave='CLI_RIESGO_AVISO_DIAS' AND NOT EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
