/* Configuración institucional E7-16 · pago por orden judicial en el canal SIS.
   Requisitos: migraciones 202612161600_e716_pago_judicial en CooperativaDB y SeguridadDB.
   Valores en SESSION_CONTEXT (aprobados por la institución, no se inventan aquí):
   - migration_database: nombre de esta base.
   - e716_procesamiento: código de procesamiento de 6 dígitos (Transacciones).
   - e716_prefijo: prefijo de comprobante de 3 letras, exclusivo de esta operación.
   - e716_accion: 'CONFIGURAR' (por defecto) o 'HABILITAR'.
   - e716_certificacion_operativa: 'CONFIRMADA' solo para HABILITAR, tras la
     verificación de SeguridadDB, WorkOS, E5-08 y los auxiliares contables.
   CONFIGURAR crea la fila SIS con Permitido=0: la operación responde 503 hasta habilitarla.
   HABILITAR pasa la fila a Permitido=1 solo si la plantilla CUENTAS_RETENCION_PAGO está
   aprobada y vigente con exactamente: DEBITO PRODUCTO RESTRINGIDO y CREDITO CONTRAPRODUCTO
   CAPITAL, ambos sobre PRINCIPAL y sin cuenta fija. Antes de habilitar, confirmar en SeguridadDB
   RET-EJECUTAR y en WorkOS los permisos ret-ejecutar y ret-ejecutar:aprobar (personas distintas).
   Idempotente; rechaza diferencias con la fila existente. Para deshabilitar, poner Permitido=0
   a mano: también bloquea los reversos de la operación. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57716, N'Confirme la base destino de E7-16.', 1;

DECLARE @procesamiento varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e716_procesamiento'));
DECLARE @prefijo varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e716_prefijo'));
DECLARE @accion varchar(32)=COALESCE(CONVERT(varchar(32),SESSION_CONTEXT(N'e716_accion')),'CONFIGURAR');
IF @accion NOT IN ('CONFIGURAR','HABILITAR')
    THROW 57716, N'Acción no válida: CONFIGURAR o HABILITAR.', 1;
IF @accion='HABILITAR' AND COALESCE(CONVERT(nvarchar(32),SESSION_CONTEXT(N'e716_certificacion_operativa')),N'')<>N'CONFIRMADA'
    THROW 57716, N'Confirme la certificación operativa antes de habilitar SIS.', 1;
IF @procesamiento IS NULL OR DATALENGTH(@procesamiento)<>6 OR @procesamiento LIKE '%[^0-9]%'
   OR @prefijo IS NULL OR DATALENGTH(@prefijo)<>3
   OR @prefijo COLLATE Latin1_General_100_BIN2 LIKE '%[^A-Z]%'
    THROW 57716, N'Faltan el código de procesamiento (6 dígitos) o el prefijo (3 letras) aprobados.', 1;

BEGIN TRANSACTION;
DECLARE @sis int=(SELECT IdCanal FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoCanal='SIS' AND Estado='A' AND RequiereJornadaCaja=0);
IF @sis IS NULL OR NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Ejecucion_Retencion'
      AND Naturaleza='D' AND Estado='A' AND AfectaSaldo=1)
    THROW 57716, N'Faltan el canal SIS sin jornada o el tipo Ejecucion_Retencion (migración 202612161600).', 1;

IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK,HOLDLOCK)
           WHERE PrefijoComprobante=@prefijo AND CodigoTipo<>'Ejecucion_Retencion')
    THROW 57716, N'Otra operación ya usa ese prefijo de comprobante.', 1;

IF EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCanal=@sis AND CodigoTipo='Ejecucion_Retencion'
      AND EXISTS (SELECT CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante
                  EXCEPT SELECT @procesamiento,'CUENTAS_RETENCION_PAGO',NULL,@prefijo))
    THROW 57716, N'La configuración SIS existente de E7-16 difiere de los valores solicitados.', 1;

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT 'Ejecucion_Retencion',@sis,0,@procesamiento,'CUENTAS_RETENCION_PAGO',NULL,@prefijo
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK,HOLDLOCK)
                  WHERE IdCanal=@sis AND CodigoTipo='Ejecucion_Retencion');

IF @accion='HABILITAR'
BEGIN
    IF COL_LENGTH(N'Cuentas.Retencion', N'MontoPagado') IS NULL
       OR OBJECT_ID(N'Cuentas.PagoJudicial', N'U') IS NULL
        THROW 57716, N'Faltan las migraciones judiciales del PR #790.', 1;
    IF (SELECT COUNT(*) FROM Catalogo.ClaseDocumentoCliente WITH (HOLDLOCK)
        WHERE Codigo IN ('ORDEN_PAGO_JUDICIAL','LEVANTAMIENTO_JUDICIAL')
          AND Estado='A' AND ObligatorioNatural=0 AND ObligatorioJuridico=0) <> 2
        THROW 57716, N'Faltan las dos clases documentales judiciales activas.', 1;
    DECLARE @hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
    DECLARE @plantilla int = (
        SELECT TOP (1) p.IdPlantillaAsiento
        FROM Contabilidad.PlantillaAsiento p
        JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=p.IdTipoAsiento
        JOIN Contabilidad.ConceptoContable c ON c.IdConceptoContable=p.IdConceptoContable
        WHERE p.CodigoPlantilla='CUENTAS_RETENCION_PAGO' AND p.Estado=1 AND p.AprobadoPor IS NOT NULL
          AND t.Codigo='CUENTAS_RETENCION_PAGO' AND t.Estado='A' AND t.EsManual=0
          AND c.CodigoConcepto='CUENTAS_RETENCION_PAGO' AND c.Estado='Activo'
          AND p.VigenciaDesde<=@hoy AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta>=@hoy)
        ORDER BY p.VigenciaDesde DESC, p.Version DESC);
    IF @plantilla IS NULL
        THROW 57716, N'Falta la plantilla CUENTAS_RETENCION_PAGO aprobada y vigente (E4-03).', 1;
    IF (SELECT COUNT(*) FROM Contabilidad.PlantillaAsientoDetalle WHERE IdPlantillaAsiento=@plantilla) <> 2
       OR EXISTS (
           SELECT lado,origen,rol FROM (VALUES ('DEBITO','PRODUCTO','RESTRINGIDO'),
                                              ('CREDITO','CONTRAPRODUCTO','CAPITAL')) e(lado,origen,rol)
           EXCEPT
           SELECT d.TipoMovimiento,d.OrigenCuenta,d.CodigoRol FROM Contabilidad.PlantillaAsientoDetalle d
           WHERE d.IdPlantillaAsiento=@plantilla AND d.ComponenteImporte='PRINCIPAL' AND d.IdCuentaContable IS NULL)
        THROW 57716, N'La plantilla CUENTAS_RETENCION_PAGO no tiene las dos líneas esperadas.', 1;
    UPDATE Transacciones.TipoTransaccionCanal SET Permitido=1
    WHERE IdCanal=@sis AND CodigoTipo='Ejecucion_Retencion' AND Permitido=0;
END;

SELECT CodigoTipo,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal
WHERE IdCanal=@sis AND CodigoTipo='Ejecucion_Retencion';
COMMIT TRANSACTION;
