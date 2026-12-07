/* E10-03 · Solicitudes de abastecimiento/descarga de ATM con doble custodia, y prefijo del
   comprobante del retiro ATM (CooperativaDB). Aditiva y repetible.
   Verificado contra el esquema real: ATM.ATM, ATM.GavetaMovimiento y ATM.CuadreATM ya traen
   todo lo necesario y NO se modifican (estados A/I/M; tipos RETIRO/ABASTECIMIENTO/DESCARGA). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
IF OBJECT_ID(N'ATM.ATM',N'U') IS NULL THROW 57611,'Falta ATM.ATM.',1;
IF OBJECT_ID(N'ATM.Gaveta',N'U') IS NULL THROW 57611,'Falta ATM.Gaveta.',1;
IF OBJECT_ID(N'Boveda.Boveda',N'U') IS NULL THROW 57611,'Falta Boveda.Boveda.',1;
BEGIN TRANSACTION;

/* E10-03: abastecimiento y descarga son una solicitud (quien registra) y una confirmación de
   otra persona (doble custodia). La ejecución mueve bóveda, gavetas y asiento en un commit. */
IF OBJECT_ID(N'ATM.SolicitudEfectivoATM',N'U') IS NULL
    CREATE TABLE ATM.SolicitudEfectivoATM (
        IdSolicitud bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_SolicitudEfectivoATM PRIMARY KEY,
        IdATM int NOT NULL REFERENCES ATM.ATM (IdATM),
        IdBoveda int NOT NULL REFERENCES Boveda.Boveda (IdBoveda),
        Tipo varchar(14) NOT NULL CONSTRAINT CK_SolicitudEfectivoATM_Tipo CHECK (Tipo IN ('Abastecimiento','Descarga')),
        Estado varchar(12) NOT NULL CONSTRAINT DF_SolicitudEfectivoATM_Estado DEFAULT ('Pendiente')
            CONSTRAINT CK_SolicitudEfectivoATM_Estado CHECK (Estado IN ('Pendiente','Confirmada','Rechazada')),
        DetalleJSON nvarchar(max) NOT NULL,
        Monto decimal(18,2) NOT NULL CONSTRAINT CK_SolicitudEfectivoATM_Monto CHECK (Monto > 0),
        Observaciones varchar(300) NULL,
        SolicitadoPor int NOT NULL,
        FechaSolicitud datetime2 NOT NULL,
        ResueltoPor int NULL,
        FechaResolucion datetime2 NULL,
        MotivoRechazo varchar(200) NULL,
        IdMovimientoBoveda bigint NULL,
        IdAsientoContable int NULL REFERENCES Contabilidad.AsientoContable (IdAsientoContable),
        CONSTRAINT CK_SolicitudEfectivoATM_DobleCustodia CHECK (Estado <> 'Confirmada' OR ResueltoPor <> SolicitadoPor)
    );

/* E10-01: prefijo del comprobante del retiro ATM (lo exige el catálogo por canal). */
IF COL_LENGTH(N'Transacciones.TipoTransaccionCanal',N'PrefijoComprobante') IS NOT NULL
    EXEC(N'UPDATE c SET PrefijoComprobante = ''ATM''
           FROM Transacciones.TipoTransaccionCanal c
           JOIN Canal.Canal k ON k.IdCanal = c.IdCanal
           WHERE k.CodigoCanal = ''ATM'' AND c.PrefijoComprobante IS NULL;');
COMMIT TRANSACTION;
