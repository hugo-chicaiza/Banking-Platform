SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 56423, 'Confirme la base destino.', 1;
IF SCHEMA_ID('E201') IS NULL RETURN;
IF OBJECT_ID('E201.ConsumoE008') IS NULL
    THROW 56423, 'Se requiere la cola central de E2-01.', 1;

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

    DECLARE @libro TABLE (Codigo varchar(40) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2), Lineas bigint);
    INSERT @libro
    SELECT COALESCE(sp.CodigoSubProducto,''SIN_MAPEO''),
           SUM(CASE WHEN m.TipoMovimiento=''CREDITO'' THEN m.Monto ELSE -m.Monto END),
           COUNT_BIG(*)
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion=m.IdTransaccion
    LEFT JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta
    LEFT JOIN ProductosFinancieros.SubProducto sp ON sp.IdSubProducto=c.IdSubProducto
    WHERE cc.CodigoCuenta=''210135'' AND a.Estado IN (''CONTABILIZADO'',''REVERSADO'')
    GROUP BY COALESCE(sp.CodigoSubProducto,''SIN_MAPEO'');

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
           COALESCE(j.DineroInicial,0)+COALESCE(d.Monto,0)+COALESCE(m.Monto,0)-COALESCE(v.Monto,0)
    FROM Caja.JornadasCaja j
    JOIN Caja.CajaFisica c ON c.IdCajaFisica=j.IdCajaFisica
    OUTER APPLY (SELECT SUM(Monto) Monto FROM Caja.DotacionesCaja
        WHERE IdJornadaCaja=j.IdJornadaCaja AND TipoDotacion=''ADICIONAL'' AND Estado<>''ANULADA'') d
    OUTER APPLY (SELECT SUM(CASE WHEN t.Naturaleza=''I'' THEN m.Monto ELSE -m.Monto END) Monto
        FROM Caja.MovimientosCaja m JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja=m.IdTipoMovimiento
        WHERE m.IdJornadaCaja=j.IdJornadaCaja) m
    OUTER APPLY (SELECT SUM(Monto) Monto FROM Caja.DevolucionesCaja
        WHERE IdJornadaCaja=j.IdJornadaCaja AND Estado=''REGISTRADA'') v
    WHERE j.FechaHoraCierre IS NULL
    UNION ALL
    SELECT ''11010515'', CONCAT(''ATM:'',a.IdATM), CONCAT(a.CodigoATM,'' - '',a.Ubicacion),
           a.IdAgencia, COALESCE(s.Monto,0)
    FROM ATM.ATM a
    OUTER APPLY (SELECT SUM(g.CantidadActual*d.Valor) Monto FROM ATM.Gaveta g
        JOIN Catalogo.Denominacion d ON d.IdDenominacion=g.IdDenominacion WHERE g.IdATM=a.IdATM) s;

    DECLARE @operativo TABLE (Codigo varchar(8) COLLATE DATABASE_DEFAULT PRIMARY KEY, Saldo decimal(38,2));
    INSERT @operativo
    SELECT v.Codigo, COALESCE(SUM(c.Saldo),0)
    FROM (VALUES (''21013505'',''AHO001-PN''),(''21013510'',''AHO001-PJ'')) v(Codigo,Subproducto)
    LEFT JOIN ProductosFinancieros.SubProducto sp ON sp.CodigoSubProducto=v.Subproducto
    LEFT JOIN Cuentas.Cuenta c ON c.IdSubProducto=sp.IdSubProducto
    GROUP BY v.Codigo;
    INSERT @operativo
    SELECT codigoAuxiliar,SUM(saldoOperativo) FROM @custodios GROUP BY codigoAuxiliar;

    SELECT (SELECT @Agencia AS idAgencia, @idFecha AS idFechaContable, @fecha AS fechaContable,
        CONVERT(varchar(33),@ahora,126) AS fechaCaptura,
        CONVERT(varchar(45),(SELECT COALESCE(SUM(Saldo),0) FROM @libro)) AS libro210135,
        CONVERT(varchar(45), (SELECT SaldoPropio FROM E201.vw_SaldoPropio WHERE CodigoCuenta=''110105'')) AS libro110105,
        (SELECT COALESCE(SUM(Lineas),0) FROM @libro WHERE Codigo NOT IN (''AHO001-PN'',''AHO001-PJ'')) AS lineasSinMapeo,
        JSON_QUERY((SELECT v.Codigo AS codigoAuxiliar,
            CONVERT(varchar(45),COALESCE(c.SaldoPropio,0)) AS saldoContable,
            CONVERT(varchar(45),l.Saldo) AS saldoOrigenMapeado,
            CONVERT(varchar(45),COALESCE(o.Saldo,0)) AS saldoOperativo
            FROM (VALUES (''11010505'',''''),(''11010510'',''''),(''11010515'',''''),
                         (''21013505'',''AHO001-PN''),(''21013510'',''AHO001-PJ'')) v(Codigo,Subproducto)
            LEFT JOIN E201.vw_SaldoPropio c ON c.CodigoCuenta=v.Codigo
            LEFT JOIN @operativo o ON o.Codigo=v.Codigo
            LEFT JOIN @libro l ON l.Codigo=v.Subproducto
            ORDER BY v.Codigo FOR JSON PATH)) AS auxiliares,
        JSON_QUERY((SELECT codigoAuxiliar,idCustodio,nombre,idAgencia,
                    CONVERT(varchar(45),saldoOperativo) AS saldoOperativo
                    FROM @custodios ORDER BY codigoAuxiliar,idCustodio FOR JSON PATH)) AS custodios
        FOR JSON PATH,WITHOUT_ARRAY_WRAPPER) AS Contexto;
END');
GRANT EXECUTE ON E201.usp_ContextoPreparacion TO E201_ServicioWorkOS;
GRANT EXECUTE ON Contabilidad.usp_GenerarNumeroAsiento TO E201_ServicioWorkOS;
COMMIT;
