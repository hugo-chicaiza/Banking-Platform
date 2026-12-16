/* CooperativaDB. Ejecutar tras certificar E5-08 en el entorno y antes de habilitar SIS.
   Certificar carga, análisis limpio, acceso autorizado y auditoría de documentos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57716, N'Confirme la base destino de las clases documentales.', 1;
IF OBJECT_ID(N'Catalogo.ClaseDocumentoCliente', N'U') IS NULL
   OR COL_LENGTH(N'Clientes.ClienteArchivo', N'EstadoAnalisis') IS NULL
   OR COL_LENGTH(N'Clientes.ClienteArchivo', N'HashSha256') IS NULL
   OR COL_LENGTH(N'Cuentas.Retencion', N'MontoPagado') IS NULL
   OR OBJECT_ID(N'Cuentas.PagoJudicial', N'U') IS NULL
    THROW 57716, N'Faltan E5-08 o las migraciones judiciales del PR #790.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF (SELECT COUNT(*) FROM Catalogo.ClaseDocumentoCliente WITH (UPDLOCK,HOLDLOCK)
        WHERE Codigo IN ('ORDEN_PAGO_JUDICIAL','LEVANTAMIENTO_JUDICIAL')
          AND ObligatorioNatural=0 AND ObligatorioJuridico=0 AND Estado IN ('A','I')) <> 2
        THROW 57716, N'Faltan las clases judiciales o su obligatoriedad es incompatible.', 1;

    UPDATE Catalogo.ClaseDocumentoCliente SET Estado='A'
    WHERE Codigo IN ('ORDEN_PAGO_JUDICIAL','LEVANTAMIENTO_JUDICIAL') AND Estado='I';

    SELECT Codigo,Estado,ObligatorioNatural,ObligatorioJuridico
    FROM Catalogo.ClaseDocumentoCliente
    WHERE Codigo IN ('ORDEN_PAGO_JUDICIAL','LEVANTAMIENTO_JUDICIAL') ORDER BY Codigo;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
