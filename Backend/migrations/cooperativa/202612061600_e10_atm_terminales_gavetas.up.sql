/* E10-02/E10-03 · Terminales, gavetas y enlace contable del ATM (CooperativaDB).
   Aditiva y repetible. No toca datos existentes salvo ampliar el CHECK de estado.
   Estados del terminal: A activo · I fuera de servicio · M mantenimiento · R retirado.
   El DDL de ATM.* no está versionado: la migración exige que las tablas existan y solo agrega. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57610,'Falta confirmar la base destino de E10.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57610,'La migracion requiere CooperativaDB.',1;
IF OBJECT_ID(N'ATM.ATM',N'U') IS NULL THROW 57611,'Falta ATM.ATM.',1;
IF OBJECT_ID(N'ATM.Gaveta',N'U') IS NULL THROW 57611,'Falta ATM.Gaveta.',1;
BEGIN TRANSACTION;

IF COL_LENGTH(N'ATM.ATM',N'Ubicacion') IS NULL
    ALTER TABLE ATM.ATM ADD Ubicacion varchar(200) NULL;
IF COL_LENGTH(N'ATM.ATM',N'NumeroSerieATM') IS NULL
    ALTER TABLE ATM.ATM ADD NumeroSerieATM varchar(50) NULL;
IF COL_LENGTH(N'ATM.ATM',N'FechaUltimoMantenimiento') IS NULL
    ALTER TABLE ATM.ATM ADD FechaUltimoMantenimiento date NULL;
IF COL_LENGTH(N'ATM.ATM',N'MotivoEstado') IS NULL
    ALTER TABLE ATM.ATM ADD MotivoEstado varchar(200) NULL;

/* El export de ATM.ATM no trae el CHECK de Estado: se reemplaza el existente (si lo hay). */
DECLARE @drop nvarchar(max) = N'';
SELECT @drop += N'ALTER TABLE ATM.ATM DROP CONSTRAINT ' + QUOTENAME(cc.name) + N';'
FROM sys.check_constraints cc
WHERE cc.parent_object_id = OBJECT_ID(N'ATM.ATM')
  AND cc.name <> N'CK_ATM_Estado_E10'
  AND cc.definition LIKE N'%Estado%'
  AND cc.definition NOT LIKE N'%TipoTerminal%';
IF LEN(@drop) > 0 EXEC (@drop);
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints
               WHERE name = N'CK_ATM_Estado_E10' AND parent_object_id = OBJECT_ID(N'ATM.ATM'))
    ALTER TABLE ATM.ATM ADD CONSTRAINT CK_ATM_Estado_E10 CHECK (Estado IN ('A','I','M','R'));

/* E10-03: ATM.GavetaMovimiento ya existe (issues ATM-03/ATM-14). Solo se enlazan, de forma
   aditiva y nula, la solicitud de efectivo y el asiento; las demás columnas ya existen y NO
   se crean aquí. ATM.CuadreATM no se modifica en esta entrega. */
IF OBJECT_ID(N'ATM.GavetaMovimiento',N'U') IS NULL THROW 57611,'Falta ATM.GavetaMovimiento.',1;
IF COL_LENGTH(N'ATM.GavetaMovimiento',N'IdSolicitud') IS NULL ALTER TABLE ATM.GavetaMovimiento ADD IdSolicitud bigint NULL;
IF COL_LENGTH(N'ATM.GavetaMovimiento',N'IdAsientoContable') IS NULL
    EXEC(N'ALTER TABLE ATM.GavetaMovimiento ADD IdAsientoContable int NULL
        CONSTRAINT FK_GavetaMovimiento_Asiento REFERENCES Contabilidad.AsientoContable (IdAsientoContable);');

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
