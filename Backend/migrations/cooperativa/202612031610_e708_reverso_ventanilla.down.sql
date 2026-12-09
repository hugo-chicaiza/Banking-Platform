SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57728, 'Confirme CooperativaDB para E7-08.', 1;
BEGIN TRANSACTION;
DECLARE @TiposCreados tinyint=COALESCE((
    SELECT CONVERT(tinyint,value) FROM sys.extended_properties
    WHERE class=1 AND major_id=OBJECT_ID(N'Caja.TipoMovimientoCaja') AND minor_id=0
      AND name=N'E708_TiposMovimientoCreados'
),0);
IF EXISTS (
    SELECT 1 FROM Caja.MovimientosCaja m JOIN Caja.TipoMovimientoCaja t
      ON t.IdTipoMovimientoCaja=m.IdTipoMovimiento
    WHERE (t.Codigo='REVERSO_RETIRO' AND (@TiposCreados & 1)=1)
       OR (t.Codigo='REVERSO_DEPOSITO' AND (@TiposCreados & 2)=2)
)
    THROW 57728, 'El tipo de movimiento tiene evidencia y se conserva.', 1;
DELETE FROM Caja.TipoMovimientoCaja
WHERE (Codigo='REVERSO_RETIRO' AND (@TiposCreados & 1)=1)
   OR (Codigo='REVERSO_DEPOSITO' AND (@TiposCreados & 2)=2);
IF @TiposCreados<>0
    EXEC sys.sp_dropextendedproperty @name=N'E708_TiposMovimientoCreados',
        @level0type=N'SCHEMA', @level0name=N'Caja',
        @level1type=N'TABLE', @level1name=N'TipoMovimientoCaja';
DELETE v FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
WHERE p.Clave='FUNCION_TRANSACCION_REVERSO' AND v.Valor='false'
  AND v.VigenciaDesde='20260101' AND v.CreadoPor IS NULL;
DELETE p FROM Parametros.Parametro p WHERE p.Clave='FUNCION_TRANSACCION_REVERSO'
AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro);

DECLARE @TipoOriginal nvarchar(3700), @TipoInstalado nvarchar(3700);
SELECT @TipoOriginal=CONVERT(nvarchar(3700),value)
FROM sys.extended_properties
WHERE class=1 AND major_id=OBJECT_ID(N'Cuentas.CuentaEvento') AND minor_id=0
  AND name=N'E708_CuentaEventoTipoOriginal';
IF @TipoOriginal IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Cuentas.CuentaEvento WITH (TABLOCKX,HOLDLOCK)
               WHERE TipoEvento='ReversoActivacion')
        THROW 57728, 'Existen reversos de activacion y se conserva el catalogo.', 1;
    SELECT @TipoInstalado=CONVERT(nvarchar(3700),value)
    FROM sys.extended_properties
    WHERE class=1 AND major_id=OBJECT_ID(N'Cuentas.CuentaEvento') AND minor_id=0
      AND name=N'E708_CuentaEventoTipoInstalado';
    IF @TipoInstalado IS NULL OR COALESCE(
           OBJECT_DEFINITION(OBJECT_ID(N'Cuentas.CK_CuentaEvento_Tipo', N'C')), N''
       ) <> @TipoInstalado
        THROW 57728, 'La restriccion cambio despues de E7-08. Revise antes de revertir.', 1;
    ALTER TABLE Cuentas.CuentaEvento DROP CONSTRAINT CK_CuentaEvento_Tipo;
    DECLARE @DDL nvarchar(max) = N'ALTER TABLE Cuentas.CuentaEvento WITH CHECK
        ADD CONSTRAINT CK_CuentaEvento_Tipo CHECK (' + @TipoOriginal + N');';
    EXEC sys.sp_executesql @DDL;
    EXEC sys.sp_dropextendedproperty
        @name=N'E708_CuentaEventoTipoOriginal',
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'CuentaEvento';
    EXEC sys.sp_dropextendedproperty
        @name=N'E708_CuentaEventoTipoInstalado',
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'CuentaEvento';
END;
COMMIT TRANSACTION;
