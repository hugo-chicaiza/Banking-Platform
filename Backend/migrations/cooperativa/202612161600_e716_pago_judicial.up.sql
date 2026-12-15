/* E7-16 · Catálogo del pago por orden judicial.
   - Tipo de transacción Ejecucion_Retencion (débito que afecta saldo), que exige
     app/modules/cuentas/pago_retencion._configuracion.
   - Tipo de asiento automático y concepto CUENTAS_RETENCION_PAGO (módulo Cuentas), para que
     Contabilidad registre la plantilla por la API de plantillas (E4-03) con su aprobación.
   No crea la plantilla ni la fila SIS: el código de procesamiento, el prefijo y la plantilla
   son decisiones institucionales (scripts/sql/e7/configurar_e716_pago_judicial.sql).
   Lo que usa Modulo y RequiereAprobacion (202612082000) va con sp_executesql, porque se
   compila al ejecutarse.
   Repetible: una fila compatible se conserva; una distinta detiene todo. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57716,N'Falta confirmar la base destino de E7-16.',1;
IF OBJECT_ID(N'Cuentas.Retencion',N'U') IS NULL OR COL_LENGTH(N'Contabilidad.TiposAsiento',N'Modulo') IS NULL
   OR COL_LENGTH(N'Contabilidad.TiposAsiento',N'RequiereAprobacion') IS NULL
    THROW 57716,N'Faltan las migraciones de E6-05 (retenciones) y 202612082000 (módulo de tipos de asiento).',1;
BEGIN TRANSACTION;
INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo)
SELECT 'Ejecucion_Retencion',N'Pago de retención por orden judicial','D',1
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTipo='Ejecucion_Retencion');
IF EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Ejecucion_Retencion'
           AND (Naturaleza<>'D' OR AfectaSaldo<>1 OR Estado<>'A'))
    THROW 57716,N'El tipo Ejecucion_Retencion existente es incompatible.',1;

EXEC sys.sp_executesql N'
INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion,EsManual,Estado,RequiereAprobacion,Modulo)
SELECT ''CUENTAS_RETENCION_PAGO'',N''Pago de retención judicial'',N''Pago de retención judicial'',0,''A'',0,''Cuentas''
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=''CUENTAS_RETENCION_PAGO'');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo=''CUENTAS_RETENCION_PAGO''
               AND EsManual=0 AND Estado=''A'' AND RequiereAprobacion=0 AND Modulo=''Cuentas'')
    THROW 57716,N''El tipo de asiento CUENTAS_RETENCION_PAGO existente es incompatible.'',1;';
INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle,Estado)
SELECT 'CUENTAS_RETENCION_PAGO',N'Pago de retención judicial','Activo'
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WITH(UPDLOCK,HOLDLOCK) WHERE CodigoConcepto='CUENTAS_RETENCION_PAGO');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='CUENTAS_RETENCION_PAGO' AND Estado='Activo')
    THROW 57716,N'El concepto CUENTAS_RETENCION_PAGO existente es incompatible.',1;
COMMIT;
