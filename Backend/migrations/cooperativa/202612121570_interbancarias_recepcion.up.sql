SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58240,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF COL_LENGTH('Transacciones.TransferenciaRecibida','Validacion') IS NULL
BEGIN
    ALTER TABLE Transacciones.TransferenciaRecibida ADD Validacion varchar(60) NULL;
    ALTER TABLE Transacciones.LoteInterbancario ADD HuellaValidacion binary(32) NULL, IdSolicitudRecepcion bigint NULL;
    CREATE UNIQUE INDEX UX_TIB_Lote_ArchivoEntrada ON Transacciones.LoteInterbancario
        (IdOrganizacion,HashArchivo) WHERE Sentido='E';
    CREATE UNIQUE INDEX UX_TIB_Recibida_ReferenciaActiva ON Transacciones.TransferenciaRecibida
        (IdOrganizacion,RedReferencia,Referencia) WHERE Estado<>'Rechazada';
    INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,EsSensible,AdmiteAgencia,ValorMinimo,ValorMaximo)
    VALUES ('TIB_ARCHIVO_MAX_BYTES','Interbancarias',N'Tamaño máximo del CSV recibido','Entero',1,1,1,1048576),
           ('TIB_ARCHIVO_MAX_LINEAS','Interbancarias',N'Cantidad máxima de registros recibidos','Entero',1,1,1,5000);
    INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
    SELECT IdParametro,CASE Clave WHEN 'TIB_ARCHIVO_MAX_BYTES' THEN '1048576' ELSE '5000' END,'20260101',NULL
    FROM Parametros.Parametro WHERE Clave IN ('TIB_ARCHIVO_MAX_BYTES','TIB_ARCHIVO_MAX_LINEAS');
END;
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Lote_Entrada_Congelada ON Transacciones.LoteInterbancario
AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdLote=d.IdLote
        WHERE d.Sentido=''E'' AND d.HuellaValidacion IS NOT NULL AND
          (i.IdLote IS NULL OR i.Sentido<>d.Sentido OR i.IdOrganizacion<>d.IdOrganizacion
           OR i.IdAgencia<>d.IdAgencia OR i.Clave<>d.Clave OR i.HashArchivo<>d.HashArchivo
           OR i.HuellaValidacion IS NULL OR i.HuellaValidacion<>d.HuellaValidacion
           OR i.VersionFormato<>d.VersionFormato OR i.FechaCorte<>d.FechaCorte
           OR i.IdFechaContable<>d.IdFechaContable OR i.Cantidad<>d.Cantidad OR i.MontoTotal<>d.MontoTotal
           OR i.CreadoPor<>d.CreadoPor OR i.FechaCreacion<>d.FechaCreacion))
        THROW 58241,N''El contenido del lote recibido es inmutable.'',1;
END');
EXEC(N'CREATE OR ALTER TRIGGER Transacciones.TR_TIB_Recibida_Contenido ON Transacciones.TransferenciaRecibida
AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdRecibida=d.IdRecibida
        WHERE d.Validacion IS NOT NULL AND
          (i.IdRecibida IS NULL OR i.IdLote<>d.IdLote OR i.IdOrganizacion<>d.IdOrganizacion
           OR i.IdAgencia<>d.IdAgencia OR i.NumeroLinea<>d.NumeroLinea OR i.RedReferencia<>d.RedReferencia
           OR i.Referencia<>d.Referencia OR i.CuentaDestino<>d.CuentaDestino OR i.Monto<>d.Monto
           OR CONVERT(varbinary(300),i.Ordenante)<>CONVERT(varbinary(300),d.Ordenante)
           OR i.Validacion IS NULL OR i.Validacion<>d.Validacion))
        THROW 58242,N''El contenido de la línea recibida es inmutable.'',1;
END');
COMMIT TRANSACTION;
