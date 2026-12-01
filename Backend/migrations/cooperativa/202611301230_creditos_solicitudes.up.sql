SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57540, 'Falta confirmar la base Cooperativa para E9-04.', 1;

DECLARE @Evaluador nvarchar(max) =
    OBJECT_DEFINITION(OBJECT_ID(N'Credito.usp_EvaluarSolicitudCredito', N'P'));
IF COALESCE(CHARINDEX(N'Credito.fn_PoliticaVigente', @Evaluador), 0) = 0
   OR COALESCE(CHARINDEX(N'WITH aplican AS', @Evaluador), 0) = 0
    THROW 57540, 'E9-04 requiere el evaluador con la politica E9-01 y las tasas por tramo.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH(N'Credito.CreditoSolicitud', N'Proposito') IS NULL
        ALTER TABLE Credito.CreditoSolicitud ADD Proposito nvarchar(150) NULL;
    IF COL_LENGTH(N'Credito.CreditoSolicitud', N'IdCuentaDestino') IS NULL
        ALTER TABLE Credito.CreditoSolicitud ADD IdCuentaDestino int NULL
            CONSTRAINT FK_Solicitud_CuentaDestino REFERENCES Cuentas.Cuenta(IdCuenta);

    IF COL_LENGTH(N'Credito.CreditoSolicitudHistorialEstado', N'EstadoAnterior') IS NULL
        ALTER TABLE Credito.CreditoSolicitudHistorialEstado ADD EstadoAnterior varchar(20) NULL;
    IF COL_LENGTH(N'Credito.CreditoSolicitudHistorialEstado', N'EstadoNuevo') IS NULL
        ALTER TABLE Credito.CreditoSolicitudHistorialEstado ADD EstadoNuevo varchar(20) NULL;
    IF COL_LENGTH(N'Credito.CreditoSolicitudHistorialEstado', N'CodigoMotivo') IS NULL
        ALTER TABLE Credito.CreditoSolicitudHistorialEstado ADD CodigoMotivo varchar(40) NULL;
    IF COL_LENGTH(N'Credito.CreditoSolicitudHistorialEstado', N'Valores') IS NULL
        ALTER TABLE Credito.CreditoSolicitudHistorialEstado ADD Valores nvarchar(max) NULL;

    ALTER TABLE Credito.CreditoSolicitud DROP CONSTRAINT
        CK_CreditoSolicitud_Estado, CK_CreditoSolicitud_Resolucion;
    ALTER TABLE Credito.CreditoSolicitud WITH CHECK ADD
        CONSTRAINT CK_CreditoSolicitud_Estado CHECK (
            Estado IN ('REGISTRADA', 'APROBADA', 'RECHAZADA', 'REVISION_MANUAL',
                       'DESISTIDA', 'VENCIDA', 'DESEMBOLSADA')
        ),
        CONSTRAINT CK_CreditoSolicitud_Resolucion CHECK (
            Estado IN ('REGISTRADA', 'REVISION_MANUAL', 'APROBADA') OR FechaResolucion IS NOT NULL
        );

    IF EXISTS (
        SELECT 1 FROM Credito.CreditoSolicitud
        WHERE IdSubProducto IS NOT NULL AND Estado IN ('REGISTRADA', 'REVISION_MANUAL', 'APROBADA')
        GROUP BY IdCliente, IdSubProducto HAVING COUNT_BIG(*) > 1
    )
        THROW 57540, 'Hay solicitudes abiertas duplicadas para un cliente y subproducto.', 1;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoSolicitud')
            AND name=N'UX_Solicitud_UnaAbierta'
    )
        CREATE UNIQUE INDEX UX_Solicitud_UnaAbierta
            ON Credito.CreditoSolicitud(IdCliente, IdSubProducto)
            WHERE IdSubProducto IS NOT NULL AND Estado IN ('REGISTRADA', 'REVISION_MANUAL', 'APROBADA');

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
