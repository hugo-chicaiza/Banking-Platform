SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57897, N'Confirme la base destino de E2-01.', 1;

BEGIN TRANSACTION;

DECLARE @Cuenta int;
SELECT @Cuenta=TRY_CONVERT(int,value)
FROM sys.extended_properties
WHERE class=1 AND major_id=OBJECT_ID(N'Contabilidad.CuentasContables') AND minor_id=0
  AND name=N'E201_202612031620_SoloAutomatica';

IF @Cuenta IS NOT NULL
BEGIN
    UPDATE Contabilidad.CuentasContables
    SET SoloAutomatica=0
    WHERE IdCuentaContable=@Cuenta AND CodigoCuenta='21011005' AND SoloAutomatica=1;

    IF @@ROWCOUNT<>1
        THROW 57897, N'La cuenta cambió después de aplicar E2-01. Revise antes de revertir.', 1;

    EXEC sys.sp_dropextendedproperty
        @name=N'E201_202612031620_SoloAutomatica',
        @level0type=N'SCHEMA', @level0name=N'Contabilidad',
        @level1type=N'TABLE', @level1name=N'CuentasContables';
END;

COMMIT TRANSACTION;
