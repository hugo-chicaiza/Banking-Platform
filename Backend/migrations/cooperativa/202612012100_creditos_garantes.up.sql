SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57550, 'Falta confirmar la base Cooperativa para E9-05.', 1;
BEGIN TRY
    BEGIN TRANSACTION;
    IF COL_LENGTH('Credito.Garante','CodigoTipoDocumento') IS NULL
        ALTER TABLE Credito.Garante ADD CodigoTipoDocumento varchar(20) NULL,
            FechaNacimiento date NULL, FechaConsentimiento datetime2(7) NULL,
            IdAgenciaRegistro char(3) NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('Credito.CreditoGarante')
                   AND name='IX_CreditoGarante_GaranteEstado')
        CREATE INDEX IX_CreditoGarante_GaranteEstado
            ON Credito.CreditoGarante(IdGarante,Estado,IdSolicitud);

    INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, ValorMinimo, ValorMaximo, EsSensible)
    SELECT x.Clave,'GarantiasCredito',x.Descripcion,x.TipoDato,0,x.Maximo,1
    FROM (VALUES
        ('CRE_GARANTE_MAX_CREDITOS',N'Máximo de créditos respaldados por garante','Entero',NULL),
        ('CRE_GARANTIA_DEPOSITO_PORCENTAJE',N'Porcentaje de depósito en garantía','Decimal',100)
    ) x(Clave,Descripcion,TipoDato,Maximo)
    WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WHERE p.Clave=x.Clave COLLATE Latin1_General_100_BIN2);

    INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
    SELECT p.IdParametro, CASE p.Clave WHEN 'CRE_GARANTE_MAX_CREDITOS' THEN N'2' ELSE N'0' END,'20000101'
    FROM Parametros.Parametro p
    WHERE p.Clave IN ('CRE_GARANTE_MAX_CREDITOS','CRE_GARANTIA_DEPOSITO_PORCENTAJE')
      AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro);
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
