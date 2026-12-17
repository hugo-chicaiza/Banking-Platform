SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 56423, 'Confirme la base destino.', 1;
IF SCHEMA_ID('E201') IS NULL RETURN;
IF OBJECT_ID('E201.usp_ContextoPreparacion','P') IS NULL
 OR OBJECT_ID('Contabilidad.CuentaProducto','U') IS NULL
 OR OBJECT_ID('Contabilidad.ClaseCuentaProducto','U') IS NULL
    THROW 56423, 'Se requieren la preparaci?n E2-01 y el cat?logo E3-05.', 1;

BEGIN TRANSACTION;
EXEC(N'CREATE OR ALTER PROCEDURE E201.usp_ContextoPreparacion
    @Agencia varchar(3), @IdPlan uniqueidentifier=NULL, @Organizacion varchar(64)=NULL
AS
BEGIN
    SET NOCOUNT ON;
    IF ISNULL(IS_ROLEMEMBER(''E201_ServicioWorkOS''),0)<>1
        THROW 56420, N''Se requiere la identidad institucional.'', 1;
    IF NOT EXISTS (
        SELECT 1 FROM Organizacion.Agencia
        WHERE IdAgencia=@Agencia AND TipoAgencia=''Matriz'' AND Estado=''A''
    ) THROW 56420, N''Se requiere una agencia Matriz activa.'', 1;

    IF @IdPlan IS NOT NULL AND EXISTS(
        SELECT 1 FROM E201.PlanCorte WITH(UPDLOCK,HOLDLOCK) WHERE IdPlan=@IdPlan
    )
    BEGIN
        SELECT p.Contenido, CONVERT(varchar(64),p.HashPlan,2) AS HashPlan,
               CONVERT(varchar(64),p.VersionObjetivo,2) AS VersionObjetivo
        FROM E201.PlanCorte p JOIN E201.PlanWorkOS w ON w.IdPlan=p.IdPlan
        WHERE p.IdPlan=@IdPlan AND w.Organizacion=@Organizacion
          AND p.HashPlan=HASHBYTES(''SHA2_256'',p.Contenido);
        RETURN;
    END;

    DECLARE @ahora datetime2=CONVERT(datetime2,SYSDATETIMEOFFSET()
        AT TIME ZONE ''SA Pacific Standard Time'');
    DECLARE @idFecha int=Contabilidad.fn_IdFechaContable(@ahora), @fecha date;
    SELECT @fecha=Fecha FROM Contabilidad.FechaContable WHERE IdFechaContable=@idFecha;
    IF @fecha IS NULL THROW 56425, N''No está configurada la fecha contable.'', 1;

    /* Elegir el CAPITAL vigente antes de filtrar los dos auxiliares de E2-01.
       Una asignaci?n de subproducto prevalece sobre la del producto y del tipo. */
    DECLARE @destinos TABLE (
        IdSubProducto int PRIMARY KEY, CodigoAuxiliar varchar(8) COLLATE DATABASE_DEFAULT
    );
    INSERT @destinos
    SELECT s.IdSubProducto, capital.CodigoCuenta
    FROM ProductosFinancieros.SubProducto s
    JOIN ProductosFinancieros.Producto p ON p.IdProducto=s.IdProducto
    JOIN ProductosFinancieros.TipoProducto tp ON tp.IdTipoProducto=p.IdTipoProducto
    CROSS APPLY (
        SELECT TOP (1) cc.CodigoCuenta
        FROM Contabilidad.ClaseCuentaProducto k
        JOIN Contabilidad.CuentaProducto v ON v.IdClase=k.IdClase
        JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=v.IdCuentaContable
        WHERE k.IdTipoProducto=p.IdTipoProducto AND k.CodigoRol=''CAPITAL'' AND k.Estado=''A''
          AND k.Situacion IS NULL AND k.Condicion IS NULL AND k.Tramo IS NULL
          AND v.Estado=''A'' AND v.VigenciaDesde<=@fecha
          AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=@fecha)
          AND (v.IdSubProducto=s.IdSubProducto OR v.IdProducto=p.IdProducto
               OR (v.IdSubProducto IS NULL AND v.IdProducto IS NULL))
        ORDER BY CASE WHEN v.IdSubProducto=s.IdSubProducto THEN 1
                      WHEN v.IdProducto=p.IdProducto THEN 2 ELSE 3 END,
                 k.Orden,k.IdClase,v.VigenciaDesde DESC,v.IdCuentaProducto DESC
    ) capital
    WHERE tp.Codigo=''CUENTA_AHORRO'' AND capital.CodigoCuenta IN (''21013505'',''21013510'');

    DECLARE @libro TABLE (
        Codigo varchar(12) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2), Lineas bigint
    );
    INSERT @libro
    SELECT COALESCE(d.CodigoAuxiliar,''SIN_MAPEO''),
           SUM(CASE WHEN m.TipoMovimiento=''CREDITO'' THEN m.Monto ELSE -m.Monto END),
           COUNT_BIG(*)
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion=m.IdTransaccion
    LEFT JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta
    LEFT JOIN @destinos d ON d.IdSubProducto=c.IdSubProducto
    WHERE cc.CodigoCuenta=''210135'' AND a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
    GROUP BY COALESCE(d.CodigoAuxiliar,''SIN_MAPEO'');

    DECLARE @custodios TABLE (
        codigoAuxiliar varchar(8) COLLATE DATABASE_DEFAULT, idCustodio varchar(60) COLLATE DATABASE_DEFAULT, nombre nvarchar(250) COLLATE DATABASE_DEFAULT,
        idAgencia varchar(3) COLLATE DATABASE_DEFAULT, saldoOperativo decimal(38,2),
        PRIMARY KEY (codigoAuxiliar,idCustodio)
    );
    INSERT @custodios
    SELECT ''11010505'', CONCAT(''BOVEDA:'',b.IdBoveda),
           CONCAT(b.CodigoBoveda,'' - Bóveda '',b.TipoBoveda), b.IdAgencia, b.SaldoActual
    FROM Boveda.Boveda b WHERE b.Estado=''A'' OR b.SaldoActual<>0
    UNION ALL
    SELECT ''11010510'', CONCAT(''JORNADA:'',j.IdJornadaCaja),
           CONCAT(c.CodigoCaja,'' - Jornada '',j.IdJornadaCaja), j.IdAgencia,
           efectivo.Saldo
    FROM Caja.JornadasCaja j
    JOIN Caja.CajaFisica c ON c.IdCajaFisica=j.IdCajaFisica
    OUTER APPLY (
        SELECT SUM(componentes.Monto) Saldo
        FROM (
            SELECT COALESCE(j.DineroInicial,0) Monto
            UNION ALL SELECT d.Monto FROM Caja.DotacionesCaja d
            WHERE d.IdJornadaCaja=j.IdJornadaCaja AND d.TipoDotacion=''ADICIONAL'' AND d.Estado<>''ANULADA''
            UNION ALL SELECT CASE WHEN t.Naturaleza=''I'' THEN m.Monto ELSE -m.Monto END
            FROM Caja.MovimientosCaja m JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja=m.IdTipoMovimiento
            WHERE m.IdJornadaCaja=j.IdJornadaCaja
            UNION ALL SELECT -v.Monto FROM Caja.DevolucionesCaja v
            WHERE v.IdJornadaCaja=j.IdJornadaCaja AND v.Estado=''REGISTRADA''
        ) componentes
    ) efectivo
    WHERE j.Estado=''ABIERTA'' AND j.FechaHoraCierre IS NULL
    UNION ALL
    SELECT ''11010515'', CONCAT(''ATM:'',a.IdATM), CONCAT(a.CodigoATM,'' - '',a.Ubicacion),
           a.IdAgencia, COALESCE(s.Monto,0)
    FROM ATM.ATM a
    OUTER APPLY (SELECT SUM(g.CantidadActual*d.Valor) Monto FROM ATM.Gaveta g
        JOIN Catalogo.Denominacion d ON d.IdDenominacion=g.IdDenominacion WHERE g.IdATM=a.IdATM) s;

    DECLARE @operativo TABLE (Codigo varchar(8) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2));
    INSERT @operativo
    SELECT d.CodigoAuxiliar,COALESCE(SUM(c.Saldo),0)
    FROM @destinos d LEFT JOIN Cuentas.Cuenta c ON c.IdSubProducto=d.IdSubProducto
    GROUP BY d.CodigoAuxiliar;
    INSERT @operativo
    SELECT codigoAuxiliar,SUM(saldoOperativo) FROM @custodios GROUP BY codigoAuxiliar;

    SELECT (SELECT @Agencia AS idAgencia, @idFecha AS idFechaContable, @fecha AS fechaContable,
        CONVERT(varchar(33),@ahora,126) AS fechaCaptura,
        CONVERT(varchar(45),(SELECT COALESCE(SUM(Saldo),0) FROM @libro)) AS libro210135,
        CONVERT(varchar(45), (SELECT SaldoPropio FROM E201.vw_SaldoPropio WHERE CodigoCuenta=''110105'')) AS libro110105,
        (SELECT COALESCE(SUM(Lineas),0) FROM @libro WHERE Codigo=''SIN_MAPEO'') AS lineasSinMapeo,
        JSON_QUERY((SELECT v.Codigo AS codigoAuxiliar,
            CONVERT(varchar(45),COALESCE(c.SaldoPropio,0)) AS saldoContable,
            CASE WHEN v.Codigo IN (''21013505'',''21013510'')
                 THEN CONVERT(varchar(45),COALESCE(l.Saldo,0)) END AS saldoOrigenMapeado,
            CONVERT(varchar(45),COALESCE(o.Saldo,0)) AS saldoOperativo
            FROM (VALUES (''11010505''),(''11010510''),(''11010515''),
                         (''21013505''),(''21013510'')) v(Codigo)
            LEFT JOIN E201.vw_SaldoPropio c ON c.CodigoCuenta=v.Codigo
            LEFT JOIN @operativo o ON o.Codigo=v.Codigo
            LEFT JOIN @libro l ON l.Codigo=v.Codigo
            ORDER BY v.Codigo FOR JSON PATH)) AS auxiliares,
        JSON_QUERY((SELECT codigoAuxiliar,idCustodio,nombre,idAgencia,
                    CONVERT(varchar(45),saldoOperativo) AS saldoOperativo
                    FROM @custodios ORDER BY codigoAuxiliar,idCustodio FOR JSON PATH)) AS custodios
        FOR JSON PATH,WITHOUT_ARRAY_WRAPPER) AS Contexto;
END');
COMMIT;
