SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57448, 'Confirme la base destino del catalogo por canal de E7-01.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.TipoTransaccionCanal', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TipoTransaccionCanal (
        CodigoTipo varchar(30) NOT NULL REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        IdCanal int NOT NULL REFERENCES Canal.Canal(IdCanal),
        Permitido bit NOT NULL,
        -- Código de procesamiento ISO 8583: exactamente seis dígitos.
        CodigoProcesamiento varchar(6) NOT NULL
            CONSTRAINT CK_TipoTransaccionCanal_Procesamiento
            CHECK (CodigoProcesamiento LIKE '[0-9][0-9][0-9][0-9][0-9][0-9]'),
        CodigoTipoAsiento varchar(30) NOT NULL,
        CodigoMovimientoCaja varchar(20) NULL,
        CONSTRAINT PK_TipoTransaccionCanal PRIMARY KEY (CodigoTipo,IdCanal)
    );
END;
IF NOT EXISTS (SELECT 1 FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK) WHERE CodigoCanal='SIS')
BEGIN
    INSERT Canal.Canal (
        CodigoCanal,NombreCanal,Descripcion,RequiereTarjeta,RequierePin,
        RequiereTerminal,RequiereJornadaCaja,Estado
    ) VALUES ('SIS','Procesos internos','Operaciones internas del sistema',0,0,0,0,'A');
    DECLARE @idSIS int=CONVERT(int,SCOPE_IDENTITY());
    EXEC sys.sp_addextendedproperty @name=N'E7401_SIS_Creado', @value=@idSIS,
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'TipoTransaccionCanal';
END;

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja)
SELECT config.Tipo,c.IdCanal,1,config.Procesamiento,config.Asiento,config.Movimiento
FROM (VALUES
    ('Deposito','VENT','210000','CAJA_DEPOSITO','DEPOSITO'),
    ('Retiro','VENT','010000','CAJA_RETIRO','RETIRO'),
    ('Retiro','ATM','010000','ATM_RETIRO',NULL)
) AS config(Tipo,Canal,Procesamiento,Asiento,Movimiento)
JOIN Canal.Canal c ON c.CodigoCanal=config.Canal
JOIN Transacciones.TipoTransaccion t ON t.CodigoTipo=config.Tipo
WHERE NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal p WITH (UPDLOCK,HOLDLOCK)
    WHERE p.CodigoTipo=config.Tipo AND p.IdCanal=c.IdCanal
);
COMMIT;
