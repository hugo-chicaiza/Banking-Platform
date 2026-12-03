SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57897, N'Confirme la base destino de E2-01.', 1;

BEGIN TRANSACTION;

DECLARE @Cuenta int, @SoloAutomatica bit;
SELECT @Cuenta=c.IdCuentaContable, @SoloAutomatica=c.SoloAutomatica
FROM Contabilidad.CuentasContables c WITH (UPDLOCK,HOLDLOCK)
JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=c.IdCuentaSuperior
WHERE c.CodigoCuenta='21011005' AND p.CodigoCuenta='210110'
  AND c.Estado=1 AND c.EsImputable=1
  AND NOT EXISTS (
      SELECT 1 FROM Contabilidad.CuentasContables h WITH (HOLDLOCK)
      WHERE h.IdCuentaSuperior=c.IdCuentaContable
  );

IF @Cuenta IS NULL
    THROW 57897, N'21011005 debe ser una hoja activa e imputable bajo 210110.', 1;

IF @SoloAutomatica=0
BEGIN
    UPDATE Contabilidad.CuentasContables
    SET SoloAutomatica=1
    WHERE IdCuentaContable=@Cuenta;

    EXEC sys.sp_addextendedproperty
        @name=N'E201_202612031620_SoloAutomatica', @value=@Cuenta,
        @level0type=N'SCHEMA', @level0name=N'Contabilidad',
        @level1type=N'TABLE', @level1name=N'CuentasContables';
END;

COMMIT TRANSACTION;
