/* Revierte E7-10 solo si ninguna jornada movió efectivo de aportes o redenciones: con
   esos movimientos el disparador anterior rechazaría cuadres correctos. Las banderas se
   borran solo si conservan el valor inicial apagado. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57910, N'Confirme la base destino del aporte en ventanilla E7-10.', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Caja.MovimientosCaja m WITH (UPDLOCK, HOLDLOCK)
           JOIN Transacciones.Transaccion t ON t.IdTransaccion = m.IdTransaccion
           WHERE t.TipoTransaccion IN ('Aporte_Certificado', 'Redencion_Certificado'))
    THROW 57910, N'Hay efectivo de aportes o redenciones en caja; el cuadre depende de E7-10.', 1;

DECLARE @disparador nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales', N'TR'));
DECLARE @cabecera int = CHARINDEX(N'TRIGGER Caja.trg_CuadreCaja_Totales', @disparador);
DECLARE @depAntes nvarchar(200) = N'WHEN t.TipoTransaccion = ''Deposito''';
DECLARE @depDespues nvarchar(200) = N'WHEN t.TipoTransaccion IN (''Deposito'', ''Aporte_Certificado'')';
DECLARE @retAntes nvarchar(200) = N'WHEN t.TipoTransaccion = ''Retiro''';
DECLARE @retDespues nvarchar(200) = N'WHEN t.TipoTransaccion IN (''Retiro'', ''Redencion_Certificado'')';

IF CHARINDEX(@depDespues, @disparador) > 0 OR CHARINDEX(@retDespues, @disparador) > 0
BEGIN
    IF @cabecera = 0 OR CHARINDEX(@depDespues, @disparador) = 0 OR CHARINDEX(@retDespues, @disparador) = 0
        THROW 57910, N'El disparador del cuadre no coincide con la versión esperada de E7-10.', 1;
    SET @disparador = REPLACE(REPLACE(@disparador, @depDespues, @depAntes), @retDespues, @retAntes);
    SET @disparador = N'CREATE OR ALTER ' + SUBSTRING(@disparador, @cabecera, LEN(@disparador));
    EXEC sys.sp_executesql @disparador;
END;

DELETE v FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_PAGO_REDENCION')
  AND v.Valor = 'false' AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor o
                  WHERE o.IdParametro = p.IdParametro AND o.IdParametroValor <> v.IdParametroValor);
DELETE p FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_PAGO_REDENCION')
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro = p.IdParametro);
COMMIT;
