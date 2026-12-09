SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57728, 'Confirme CooperativaDB para E7-08.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Caja.TipoMovimientoCaja
    WHERE (Codigo='REVERSO_RETIRO' AND Naturaleza<>'I')
       OR (Codigo='REVERSO_DEPOSITO' AND Naturaleza<>'E')
)
    THROW 57728, 'Los tipos de reverso existentes tienen otra naturaleza.', 1;
DECLARE @TiposCreados tinyint=0;
IF NOT EXISTS (SELECT 1 FROM Caja.TipoMovimientoCaja WITH (UPDLOCK,HOLDLOCK) WHERE Codigo='REVERSO_RETIRO')
BEGIN
    INSERT Caja.TipoMovimientoCaja (Codigo,Descripcion,Naturaleza)
    VALUES ('REVERSO_RETIRO','Reverso de retiro','I');
    SET @TiposCreados=@TiposCreados | 1;
END;
IF NOT EXISTS (SELECT 1 FROM Caja.TipoMovimientoCaja WITH (UPDLOCK,HOLDLOCK) WHERE Codigo='REVERSO_DEPOSITO')
BEGIN
    INSERT Caja.TipoMovimientoCaja (Codigo,Descripcion,Naturaleza)
    VALUES ('REVERSO_DEPOSITO','Reverso de deposito','E');
    SET @TiposCreados=@TiposCreados | 2;
END;
IF @TiposCreados<>0
    EXEC sys.sp_addextendedproperty @name=N'E708_TiposMovimientoCreados', @value=@TiposCreados,
        @level0type=N'SCHEMA', @level0name=N'Caja',
        @level1type=N'TABLE', @level1name=N'TipoMovimientoCaja';

INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
SELECT 'FUNCION_TRANSACCION_REVERSO','Transacciones',N'Solicitud aprobada de reverso en ventanilla','Booleano',0,1
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK,HOLDLOCK) WHERE Clave='FUNCION_TRANSACCION_REVERSO'
);
INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro,'false','20260101',NULL
FROM Parametros.Parametro p
WHERE p.Clave='FUNCION_TRANSACCION_REVERSO'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro);

-- Ampliar el catálogo de estados de cuenta sin reemplazar las reglas instaladas.
DECLARE @TipoOriginal nvarchar(max) =
    OBJECT_DEFINITION(OBJECT_ID(N'Cuentas.CK_CuentaEvento_Tipo', N'C'));
IF @TipoOriginal IS NOT NULL
   AND CHARINDEX(N'''ReversoActivacion''', @TipoOriginal) = 0
BEGIN
    IF DATALENGTH(@TipoOriginal) > 6900
        THROW 57728, 'La restriccion instalada requiere revision antes de ampliarla.', 1;
    DECLARE @TipoOriginalGuardado nvarchar(3450) = @TipoOriginal;
    EXEC sys.sp_addextendedproperty
        @name=N'E708_CuentaEventoTipoOriginal', @value=@TipoOriginalGuardado,
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'CuentaEvento';
    ALTER TABLE Cuentas.CuentaEvento DROP CONSTRAINT CK_CuentaEvento_Tipo;
    DECLARE @DDL nvarchar(max) = N'ALTER TABLE Cuentas.CuentaEvento WITH CHECK
        ADD CONSTRAINT CK_CuentaEvento_Tipo CHECK ((' + @TipoOriginal +
        N') OR TipoEvento=''ReversoActivacion'');';
    EXEC sys.sp_executesql @DDL;
    DECLARE @TipoInstalado nvarchar(3700) =
        OBJECT_DEFINITION(OBJECT_ID(N'Cuentas.CK_CuentaEvento_Tipo', N'C'));
    EXEC sys.sp_addextendedproperty
        @name=N'E708_CuentaEventoTipoInstalado', @value=@TipoInstalado,
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'CuentaEvento';
END;
COMMIT TRANSACTION;
