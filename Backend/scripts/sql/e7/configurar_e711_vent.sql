/* Configuración institucional E7-11. Completar los valores aprobados en
   SESSION_CONTEXT antes de ejecutar. El alta deja ambos tipos deshabilitados. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57902, N'Confirme la base destino de E7-11.', 1;

DECLARE @envio varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e711_procesamiento_envio'));
DECLARE @recepcion varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e711_procesamiento_recepcion'));
DECLARE @prefijo varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e711_prefijo'));
IF @envio IS NULL OR DATALENGTH(@envio)<>6 OR @envio LIKE '%[^0-9]%'
   OR @recepcion IS NULL OR DATALENGTH(@recepcion)<>6 OR @recepcion LIKE '%[^0-9]%'
    THROW 57902, N'Faltan los códigos institucionales aprobados para envío y recepción.', 1;

BEGIN TRANSACTION;
DECLARE @vent int=(SELECT IdCanal FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoCanal='VENT' AND Estado='A' AND RequiereJornadaCaja=1);
IF @vent IS NULL OR NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Transferencia_Enviada'
      AND Naturaleza='D' AND Estado='A' AND AfectaSaldo=1)
   OR NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Transferencia_Recibida'
      AND Naturaleza='C' AND Estado='A' AND AfectaSaldo=1)
    THROW 57902, N'Faltan VENT o los tipos de transferencia activos.', 1;

IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento
    WHERE CodigoPlantilla='CUENTAS_TRANSFERENCIA_INTERNA' AND Estado=1)
    THROW 57902, N'Falta la plantilla de transferencia.', 1;

IF @prefijo IS NULL
    SELECT @prefijo=MIN(PrefijoComprobante)
    FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCanal=@vent AND Permitido=1 AND CodigoTipo IN ('Deposito','Retiro')
    HAVING COUNT(*)=2 AND COUNT(PrefijoComprobante)=2
       AND MIN(PrefijoComprobante)=MAX(PrefijoComprobante);

IF @prefijo IS NULL OR DATALENGTH(@prefijo)<>3
   OR @prefijo COLLATE Latin1_General_100_BIN2 LIKE '%[^A-Z]%'
    THROW 57902, N'Falta un prefijo aprobado o común a depósito y retiro de VENT.', 1;

IF EXISTS (
    SELECT c.CodigoProcesamiento,c.CodigoTipoAsiento,c.CodigoMovimientoCaja,c.PrefijoComprobante
    FROM (VALUES ('Transferencia_Enviada',@envio),('Transferencia_Recibida',@recepcion))
         AS esperado(Tipo,Procesamiento)
    JOIN Transacciones.TipoTransaccionCanal AS c WITH (UPDLOCK,HOLDLOCK)
      ON c.IdCanal=@vent AND c.CodigoTipo=esperado.Tipo
    WHERE EXISTS (
        SELECT c.CodigoProcesamiento,c.CodigoTipoAsiento,c.CodigoMovimientoCaja,c.PrefijoComprobante
        EXCEPT SELECT esperado.Procesamiento,'CUENTAS_TRANSFERENCIA',NULL,@prefijo
    )
)
    THROW 57902, N'La configuración existente de transferencias VENT difiere de los valores solicitados.', 1;

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT x.Tipo,@vent,0,x.Procesamiento,'CUENTAS_TRANSFERENCIA',NULL,@prefijo
FROM (VALUES ('Transferencia_Enviada',@envio),('Transferencia_Recibida',@recepcion)) x(Tipo,Procesamiento)
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal c WITH (UPDLOCK,HOLDLOCK)
    WHERE c.IdCanal=@vent AND c.CodigoTipo=x.Tipo);

SELECT CodigoTipo,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal
WHERE IdCanal=@vent AND CodigoTipo IN ('Transferencia_Enviada','Transferencia_Recibida');
COMMIT TRANSACTION;
