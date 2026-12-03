/* #628 · Contabilidad.usp_E401_AplicarSaldos con el signo de cada cuenta.
   La versión de 20261117_e401_versiones.sql pone el signo con la naturaleza de la cuenta del
   movimiento y sube ese mismo monto a todas las cuentas superiores. Cuando una cuenta tiene
   naturaleza distinta a la de su superior (1499 acreedora bajo 14 deudora, 3602 deudora bajo
   36 acreedora, 74 acreedora bajo 7 deudora), el superior recibe el signo al revés.
   Esta versión sube el neto sin signo (débito - crédito) y aplica en cada cuenta su propia
   naturaleza: DEUDORA suma el neto, ACREEDORA lo resta. Si la cuenta y sus superiores tienen
   la misma naturaleza, el resultado es idéntico al de antes.
   Nuevo: 56107 si una cuenta del asiento o de sus superiores no es DEUDORA ni ACREEDORA; se
   detiene antes de tocar ningún saldo.
   Se conservan la firma, 56105 y la actualización en orden de cuenta (orden de bloqueos).
   No recalcula saldos existentes. Un solo lote y una transacción; el procedimiento va con
   sp_executesql (debe ser la primera sentencia de su lote). Idempotente. Revertir:
   .down.sql (deja la versión de 20261117_e401_versiones.sql). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57896, 'Confirme la base destino (saldos por naturaleza #628).', 1;
IF OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.usp_E401_AplicarSaldos', N'P') IS NULL
    THROW 57896, 'Faltan las cuentas, los movimientos o usp_E401_AplicarSaldos (E4-01).', 1;

BEGIN TRANSACTION;

EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE Contabilidad.usp_E401_AplicarSaldos @IdAsiento int AS
/* E4-01 y #628: suma el efecto de un asiento al Saldo de cada cuenta y de sus superiores
   (Saldo es el acumulado del subárbol). El neto (débito - crédito) sube sin signo y cada
   cuenta le aplica su naturaleza: DEUDORA +neto, ACREEDORA -neto.
   56105 sin transacción de origen; 56107 naturaleza distinta de DEUDORA o ACREEDORA. */
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT=0 THROW 56105, N''Se requiere la transacción de origen.'', 1;
    DECLARE @Deltas TABLE (IdCuenta int PRIMARY KEY, Monto decimal(18,2));
    ;WITH crudo AS (
        SELECT m.IdCuentaContable,
               SUM(CASE WHEN m.TipoMovimiento=''DEBITO'' THEN m.Monto ELSE -m.Monto END) AS Neto
        FROM Contabilidad.MovimientosContables m
        WHERE m.IdAsientoContable=@IdAsiento
        GROUP BY m.IdCuentaContable
    ),
    arbol AS (
        SELECT c.IdCuentaContable,c.IdCuentaSuperior,k.Neto
        FROM crudo k JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=k.IdCuentaContable
        UNION ALL
        SELECT p.IdCuentaContable,p.IdCuentaSuperior,a.Neto
        FROM arbol a JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=a.IdCuentaSuperior
    )
    -- El signo va fuera del SUM: una naturaleza desconocida da NULL sin sumar NULL
    -- (el aviso 8153 taparía el 56107 en el cliente).
    INSERT @Deltas
    SELECT a.IdCuentaContable,
           CONVERT(decimal(18,2),CASE c.Naturaleza WHEN ''DEUDORA'' THEN SUM(a.Neto)
                                                   WHEN ''ACREEDORA'' THEN -SUM(a.Neto) END)
    FROM arbol a JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=a.IdCuentaContable
    GROUP BY a.IdCuentaContable,c.Naturaleza
    OPTION (MAXRECURSION 100);
    IF EXISTS (SELECT 1 FROM @Deltas WHERE Monto IS NULL)
        THROW 56107, N''Una cuenta del asiento o de sus superiores no tiene naturaleza DEUDORA ni ACREEDORA.'', 1;
    DECLARE @Cuenta int, @Monto decimal(18,2);
    DECLARE cuentas CURSOR LOCAL FAST_FORWARD FOR SELECT IdCuenta,Monto FROM @Deltas ORDER BY IdCuenta;
    OPEN cuentas;
    FETCH NEXT FROM cuentas INTO @Cuenta,@Monto;
    WHILE @@FETCH_STATUS=0
    BEGIN
        UPDATE Contabilidad.CuentasContables SET Saldo=Saldo+@Monto,FechaModificacion=SYSDATETIME()
        WHERE IdCuentaContable=@Cuenta;
        FETCH NEXT FROM cuentas INTO @Cuenta,@Monto;
    END;
    CLOSE cuentas;
    DEALLOCATE cuentas;
END;';

IF OBJECT_DEFINITION(OBJECT_ID(N'Contabilidad.usp_E401_AplicarSaldos')) NOT LIKE N'%THROW 56107%'
    THROW 57896, 'usp_E401_AplicarSaldos no quedó con la versión por naturaleza.', 1;

COMMIT TRANSACTION;
