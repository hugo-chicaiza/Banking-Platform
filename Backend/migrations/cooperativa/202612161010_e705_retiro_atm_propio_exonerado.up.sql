/* E7-05 (#402), decisión de negocio: el retiro en cajero PROPIO no cobra comisión.
   RET-ATM (canal ATM = cajeros propios) queda exonerada al 100 % con una regla trazable
   (TRX_COMISION_EXONERADA); el catálogo y su asociación a Retiro/ATM no cambian.
   RET-ATMOR y RET-ATMT quedan para cajero/tarjeta de otra entidad. Requiere 202612161000. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57353, N'Confirme la base destino de E7-05.', 1;
IF COL_LENGTH(N'Transacciones.ExoneracionComision', N'Codigo') IS NULL
    THROW 57354, N'Falta la migración 202612161000 (Codigo/Prioridad).', 1;
IF NOT EXISTS (SELECT 1 FROM Transacciones.Comisiones WHERE CodigoComision = N'RET-ATM')
    THROW 57355, N'Falta la comisión RET-ATM.', 1;

BEGIN TRANSACTION;
EXEC(N'INSERT Transacciones.ExoneracionComision
        (IdComision, PorcentajeExonerado, VigenciaDesde, Estado, Codigo, Prioridad)
    SELECT c.IdComision, 100, c.VigenciaDesde, ''A'', ''ATM-PROPIO-RET'', 10
    FROM Transacciones.Comisiones c
    WHERE c.CodigoComision = ''RET-ATM''
      AND NOT EXISTS (SELECT 1 FROM Transacciones.ExoneracionComision WHERE Codigo = ''ATM-PROPIO-RET'');');
COMMIT;
