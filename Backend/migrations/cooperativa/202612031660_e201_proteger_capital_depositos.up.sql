SET XACT_ABORT ON;
BEGIN TRANSACTION;

-- Las ramas se toman de E3-05. La protección cubre el capital de ahorro y corriente.
EXEC sys.sp_executesql N'
CREATE OR ALTER TRIGGER Contabilidad.trg_CuentasContables_CapitalDepositos
ON Contabilidad.CuentasContables
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF NOT UPDATE(EsImputable)
        RETURN;

    UPDATE cuenta
    SET SoloAutomatica = 1
    FROM Contabilidad.CuentasContables AS cuenta
    JOIN inserted AS nueva ON nueva.IdCuentaContable = cuenta.IdCuentaContable
    LEFT JOIN deleted AS anterior ON anterior.IdCuentaContable = nueva.IdCuentaContable
    WHERE cuenta.EsImputable = 1 AND cuenta.SoloAutomatica = 0
      AND (anterior.IdCuentaContable IS NULL OR anterior.EsImputable = 0)
      AND EXISTS (
          SELECT 1
          FROM Contabilidad.ClaseCuentaProducto AS clase
          JOIN ProductosFinancieros.TipoProducto AS tipo ON tipo.IdTipoProducto = clase.IdTipoProducto
          WHERE clase.Estado = ''A'' AND clase.CodigoRol = ''CAPITAL''
            AND tipo.Codigo IN (''CUENTA_AHORRO'', ''CUENTA_CORRIENTE'')
            AND cuenta.CodigoCuenta LIKE clase.CuentaBase + ''%''
      );
END;';

EXEC sys.sp_executesql N'
CREATE OR ALTER TRIGGER Contabilidad.trg_CuentaProducto_CapitalDepositos
ON Contabilidad.CuentaProducto
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
        FROM inserted AS asignacion
        JOIN Contabilidad.ClaseCuentaProducto AS clase ON clase.IdClase = asignacion.IdClase
        JOIN ProductosFinancieros.TipoProducto AS tipo ON tipo.IdTipoProducto = clase.IdTipoProducto
        JOIN Contabilidad.CuentasContables AS cuenta ON cuenta.IdCuentaContable = asignacion.IdCuentaContable
        LEFT JOIN deleted AS anterior ON anterior.IdCuentaProducto = asignacion.IdCuentaProducto
        WHERE asignacion.Estado = ''A'' AND clase.Estado = ''A'' AND clase.CodigoRol = ''CAPITAL''
          AND tipo.Codigo IN (''CUENTA_AHORRO'', ''CUENTA_CORRIENTE'')
          AND cuenta.SoloAutomatica = 0
          AND (anterior.IdCuentaProducto IS NULL OR anterior.Estado <> ''A''
               OR anterior.IdCuentaContable <> asignacion.IdCuentaContable
               OR anterior.IdClase <> asignacion.IdClase
               OR ISNULL(anterior.IdProducto, 0) <> ISNULL(asignacion.IdProducto, 0)
               OR ISNULL(anterior.IdSubProducto, 0) <> ISNULL(asignacion.IdSubProducto, 0)
               OR asignacion.VigenciaDesde <> anterior.VigenciaDesde
               OR (anterior.VigenciaHasta IS NOT NULL
                   AND (asignacion.VigenciaHasta IS NULL OR asignacion.VigenciaHasta > anterior.VigenciaHasta)))
    )
        THROW 57904, N''CUENTA_SOLO_AUTOMATICA_REQUERIDA: el capital de depósitos requiere una cuenta de uso automático.'', 1;
END;';

COMMIT TRANSACTION;
