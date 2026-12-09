SET XACT_ABORT ON;
SET NOCOUNT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57686, 'Confirme CooperativaDB para la reconstruccion de creditos.', 1;
IF OBJECT_ID(N'Credito.Credito', N'U') IS NULL OR COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57686, 'Falta aplicar el esquema base de E9-08.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @Origen TABLE (
        IdDesembolso bigint PRIMARY KEY,
        IdSolicitud bigint NOT NULL,
        IdCliente int NOT NULL,
        IdSubProducto int NULL,
          IdAgencia char(3) COLLATE DATABASE_DEFAULT NOT NULL,
        IdCuenta int NOT NULL,
        Monto decimal(18,2) NOT NULL,
        Tasa decimal(6,4) NOT NULL,
        Fecha date NOT NULL,
        Actor int NOT NULL,
        CapitalCuotas decimal(18,2) NULL,
        Pendiente decimal(18,2) NULL,
        Vencidas int NULL
    );
    INSERT @Origen
    SELECT d.IdDesembolso,s.IdSolicitud,s.IdCliente,s.IdSubProducto,s.IdAgencia,
           d.IdCuentaDesembolso,d.MontoDesembolsado,d.TasaNominalAnual,
           CONVERT(date,d.FechaDesembolso),d.DesembolsadoPor,
           q.Capital,q.Pendiente,q.Vencidas
    FROM Credito.CreditoDesembolso d WITH(UPDLOCK,HOLDLOCK)
    JOIN Credito.CreditoSolicitud s WITH(UPDLOCK,HOLDLOCK) ON s.IdSolicitud=d.IdSolicitud
    OUTER APPLY (
        SELECT SUM(c.CapitalOriginal) AS Capital,
               SUM(c.CapitalOriginal-c.CapitalAbonado) AS Pendiente,
               SUM(CASE WHEN c.Estado='VENCIDA' AND c.CapitalAbonado<c.CapitalOriginal THEN 1 ELSE 0 END) AS Vencidas
        FROM Credito.CreditoCuota c WITH(UPDLOCK,HOLDLOCK)
        WHERE c.IdSolicitud=s.IdSolicitud
    ) q
    WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL AND s.Estado='DESEMBOLSADA'
      AND NOT EXISTS (SELECT 1 FROM Credito.Credito c WITH(UPDLOCK,HOLDLOCK) WHERE c.IdSolicitud=s.IdSolicitud);

    IF EXISTS (
        SELECT 1 FROM Credito.CreditoDesembolso d
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=d.IdSolicitud
        WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL AND s.Estado<>'DESEMBOLSADA'
    ) OR EXISTS (
        SELECT 1 FROM @Origen GROUP BY IdSolicitud HAVING COUNT(*)<>1
    ) OR EXISTS (
        SELECT 1 FROM @Origen o
        LEFT JOIN Cuentas.Cuenta a ON a.IdCuenta=o.IdCuenta AND a.IdCliente=o.IdCliente
        LEFT JOIN Credito.Credito c ON c.IdSolicitud=o.IdSolicitud
        WHERE o.IdSubProducto IS NULL OR o.CapitalCuotas IS NULL OR o.CapitalCuotas<>o.Monto
           OR o.Pendiente<0 OR o.Pendiente>o.Monto OR a.IdCuenta IS NULL OR c.IdCredito IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM @Origen o JOIN Credito.CreditoCuota q ON q.IdSolicitud=o.IdSolicitud
        WHERE q.IdCredito IS NOT NULL
    )
        THROW 57687, 'Hay registros historicos inconsistentes. Consulte el diagnostico de solo lectura.', 1;

    DECLARE @Creditos TABLE (IdSolicitud bigint PRIMARY KEY, IdCredito bigint NOT NULL);
    INSERT Credito.Credito(
        NumeroCredito,IdSolicitud,IdCliente,IdSubProducto,IdAgencia,IdCuentaDesembolso,
        MontoOriginal,CapitalPendiente,TasaNominalAnual,Estado,EstadoCartera,FechaDesembolso,CreadoPor
    )
    OUTPUT inserted.IdSolicitud,inserted.IdCredito INTO @Creditos
    SELECT CONVERT(varchar(20),IdSolicitud),IdSolicitud,IdCliente,IdSubProducto,IdAgencia,IdCuenta,
           Monto,Pendiente,Tasa,
           CASE WHEN Pendiente=0 THEN 'Cancelado' WHEN Vencidas>0 THEN 'Vencido' ELSE 'Vigente' END,
           CASE WHEN Vencidas>0 THEN 'Vencida' ELSE 'PorVencer' END,Fecha,Actor
    FROM @Origen;

    INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
    SELECT c.IdCredito,'Migracion',N'Reconstruccion desde desembolso y cuotas legadas',o.Actor
    FROM @Creditos c JOIN @Origen o ON o.IdSolicitud=c.IdSolicitud;

    SELECT COUNT(*) AS CreditosReconstruidos, COALESCE(SUM(Pendiente),0) AS CapitalPendiente
    FROM @Origen;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
