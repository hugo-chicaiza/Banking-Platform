SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57501, 'Falta confirmar la base Cooperativa para E9-03.', 1;
IF SCHEMA_ID(N'Credito') IS NULL
   OR OBJECT_ID(N'Clientes.Cliente', N'U') IS NULL
   OR COL_LENGTH(N'Clientes.Cliente', N'FechaConsentimiento') IS NULL
   OR COL_LENGTH(N'Clientes.Cliente', N'ConsentimientoDatos') IS NULL
   OR OBJECT_ID(N'Auditoria.EventoPendiente', N'U') IS NULL
   OR OBJECT_ID(N'Parametros.Parametro', N'U') IS NULL
   OR OBJECT_ID(N'Parametros.ParametroValor', N'U') IS NULL
    THROW 57501, 'Faltan las estructuras de consentimiento, auditoria o parametros para E9-03.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID(N'Credito.ReporteBuro', N'U') IS NULL
        CREATE TABLE Credito.ReporteBuro (
            IdReporte bigint IDENTITY PRIMARY KEY,
            IdCliente int NOT NULL REFERENCES Clientes.Cliente(IdCliente),
            Score smallint NOT NULL,
            DiasMoraMaxima smallint NOT NULL,
            OperacionesCastigadas smallint NOT NULL,
            DeudaSistema decimal(18,2) NOT NULL,
            HistorialPositivo smallint NOT NULL,
            HistorialFraude bit NOT NULL,
            FechaConsulta datetime2(7) NOT NULL,
            ConsentimientoTitular bit NOT NULL
        );

    IF ISNULL(COLUMNPROPERTY(OBJECT_ID(N'Credito.ReporteBuro'), N'IdReporte', 'IsIdentity'),0) <> 1
       OR EXISTS (
           SELECT 1 FROM (VALUES ('IdReporte'),('IdCliente'),('Score'),('DiasMoraMaxima'),
               ('OperacionesCastigadas'),('DeudaSistema'),('HistorialPositivo'),
               ('HistorialFraude'),('FechaConsulta')) AS requerida (Nombre)
           WHERE COL_LENGTH(N'Credito.ReporteBuro', requerida.Nombre) IS NULL
       )
        THROW 57501, 'Credito.ReporteBuro no coincide con el esquema base esperado.', 1;

    IF COL_LENGTH(N'Credito.ReporteBuro', N'ConsentimientoTitular') IS NULL
        ALTER TABLE Credito.ReporteBuro ADD ConsentimientoTitular bit NULL;

    IF COL_LENGTH(N'Credito.ReporteBuro', N'Origen') IS NULL
        ALTER TABLE Credito.ReporteBuro ADD
            FechaReporte date NULL,
            VigenteHasta date NULL,
            Origen varchar(10) NULL,
            ReferenciaProveedor varchar(60) NULL,
            FechaConsentimiento datetime2(7) NULL,
            ConsultadoPor int NULL;

    -- El historial anterior conserva su procedencia desconocida.
    IF OBJECT_ID(N'Credito.CK_ReporteBuro_Evidencia', N'C') IS NULL
        EXEC sys.sp_executesql N'
            ALTER TABLE Credito.ReporteBuro ADD CONSTRAINT CK_ReporteBuro_Evidencia CHECK (
                (Origen IS NULL AND FechaReporte IS NULL AND VigenteHasta IS NULL
                    AND FechaConsentimiento IS NULL AND ReferenciaProveedor IS NULL AND ConsultadoPor IS NULL)
                OR
                (Origen IS NOT NULL AND Origen IN (''Simulado'', ''Servicio'')
                    AND FechaReporte IS NOT NULL AND VigenteHasta IS NOT NULL
                    AND VigenteHasta >= FechaReporte AND FechaConsentimiento IS NOT NULL
                    AND ConsentimientoTitular IS NOT NULL AND ConsentimientoTitular = 1
                    AND ConsultadoPor IS NOT NULL)
            );';

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id=OBJECT_ID(N'Credito.ReporteBuro') AND name=N'IX_ReporteBuro_Vigencia'
    )
        EXEC sys.sp_executesql N'
            CREATE INDEX IX_ReporteBuro_Vigencia
                ON Credito.ReporteBuro (IdCliente, VigenteHasta DESC, IdReporte DESC)
                INCLUDE (FechaReporte, FechaConsentimiento) WHERE Origen IS NOT NULL;';

    EXEC sys.sp_executesql N'
        CREATE OR ALTER TRIGGER Credito.trg_ReporteBuro_SoloInsercion ON Credito.ReporteBuro
        AFTER UPDATE, DELETE AS
        BEGIN
            SET NOCOUNT ON;
            IF EXISTS (SELECT 1 FROM deleted)
                THROW 57501, N''Un reporte de buró no se modifica ni se elimina.'', 1;
        END;';

    INSERT Parametros.Parametro
        (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
    SELECT semilla.Clave,'BuroCredito',semilla.Descripcion,semilla.TipoDato,
        semilla.Unidad,semilla.Minimo,semilla.Maximo,1
    FROM (VALUES
        ('CRE_BURO_VIGENCIA_DIAS',N'Días de vigencia del reporte de buró','Entero','Dias',1,3650),
        ('CRE_BURO_ADAPTADOR',N'Adaptador para consultar el buró de crédito','Texto',NULL,NULL,NULL)
    ) semilla (Clave,Descripcion,TipoDato,Unidad,Minimo,Maximo)
    WHERE NOT EXISTS (
        SELECT 1 FROM Parametros.Parametro p
        WHERE p.Clave=semilla.Clave COLLATE Latin1_General_100_BIN2
    );

    IF EXISTS (
        SELECT 1 FROM Parametros.Parametro
        WHERE Clave IN ('CRE_BURO_VIGENCIA_DIAS', 'CRE_BURO_ADAPTADOR')
          AND (Modulo<>'BuroCredito' OR AdmiteAgencia=1
            OR (Clave='CRE_BURO_VIGENCIA_DIAS' AND TipoDato<>'Entero')
            OR (Clave='CRE_BURO_ADAPTADOR' AND TipoDato<>'Texto'))
    )
        THROW 57501, 'Hay parametros de buro con una definicion incompatible.', 1;

    INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
    SELECT p.IdParametro, semilla.Valor, CONVERT(date,'20000101',112)
    FROM (VALUES ('CRE_BURO_VIGENCIA_DIAS',N'30'),('CRE_BURO_ADAPTADOR',N'simulado')) semilla (Clave,Valor)
    JOIN Parametros.Parametro p ON p.Clave=semilla.Clave COLLATE Latin1_General_100_BIN2
    WHERE NOT EXISTS (
        SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro
    );

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
