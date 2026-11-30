/* Dev 29/11/2026: completa los requisitos de activación (E3-06) de los subproductos
   CDC Cuenta Digital, CRHP Mi Primera Casa, CRHC Hipoteca Común y CRCE Consumo Empresarial.
   Carga directa sin solicitud de aprobación (IdSolicitud NULL), autorizada para Dev.
   Idempotente: cada bloque solo inserta lo que falta.

   - CAPITAL de Cuenta Corriente (producto CTA-COR) -> 21011005 Cuenta corriente.
   - Regla de numeración de CDC: prefijo 2102, 8 dígitos, MODULO_10, sin agencia.
   - Condiciones de CRHP, CRHC y CRCE copiadas de CRCC (Crédito de Consumo Común).
   CREDITO_DESEMBOLSO_CUENTA v1 (ID 36) entra en vigencia sola el 30/11/2026. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB' THROW 57510, 'Base destino inesperada.', 1;

DECLARE @hoy date = '2026-11-29';
DECLARE @prodCor int = (SELECT IdProducto FROM ProductosFinancieros.Producto WHERE CodigoProducto = 'CTA-COR');
DECLARE @subCdc int = (SELECT s.IdSubProducto FROM ProductosFinancieros.SubProducto s
                       WHERE s.CodigoSubProducto = 'CDC' AND s.IdProducto = @prodCor);
DECLARE @claseCapital int = (SELECT k.IdClase FROM Contabilidad.ClaseCuentaProducto k
                             JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto = k.IdTipoProducto
                             WHERE t.Codigo = 'CUENTA_CORRIENTE' AND k.CodigoRol = 'CAPITAL' AND k.Estado = 'A');
DECLARE @cuentaCapital int = (SELECT IdCuentaContable FROM Contabilidad.CuentasContables
                              WHERE CodigoCuenta = '21011005' AND Estado = 1 AND EsImputable = 1);
IF @prodCor IS NULL OR @subCdc IS NULL OR @claseCapital IS NULL OR @cuentaCapital IS NULL
    THROW 57511, 'No se encontró el producto, subproducto, clase o cuenta esperados.', 1;

BEGIN TRANSACTION;

/* 1. CAPITAL de Cuenta Corriente a nivel de producto */
IF NOT EXISTS (SELECT 1 FROM Contabilidad.CuentaProducto
               WHERE IdClase = @claseCapital AND IdProducto = @prodCor AND Estado = 'A'
                 AND (VigenciaHasta IS NULL OR VigenciaHasta >= @hoy))
    INSERT Contabilidad.CuentaProducto (IdClase, IdProducto, IdSubProducto, IdCuentaContable, VigenciaDesde, Estado)
    VALUES (@claseCapital, @prodCor, NULL, @cuentaCapital, @hoy, 'A');

/* 2. Regla de numeración de CDC y su secuencia propia */
IF NOT EXISTS (SELECT 1 FROM ProductosFinancieros.ReglaNumeracion WHERE IdSubProducto = @subCdc AND Estado = 'A')
BEGIN
    IF EXISTS (SELECT 1 FROM ProductosFinancieros.ReglaNumeracion
               WHERE Estado = 'A' AND Prefijo = '2102')
        THROW 57512, 'El prefijo 2102 ya está en uso por otra regla activa.', 1;
    INSERT ProductosFinancieros.ReglaNumeracion
        (IdSubProducto, Prefijo, LongitudSecuencia, VigenciaDesde, Estado, IncluyeAgencia,
         AlgoritmoVerificador, Usada, IdSolicitud, CreadoPor, IdReglaSecuencia)
    VALUES (@subCdc, '2102', 8, @hoy, 'A', 0, 'MODULO_10', 0, NULL, NULL, NULL);
    DECLARE @regla int = SCOPE_IDENTITY();
    /* Igual que numeracion.inicial(): continúa tras la última cuenta con ese formato */
    DECLARE @ultimo bigint = (SELECT COALESCE(MAX(TRY_CONVERT(bigint, SUBSTRING(NumeroCuenta, 5, 8))), 0)
                              FROM Cuentas.Cuenta
                              WHERE LEN(NumeroCuenta) = 13 AND NumeroCuenta LIKE '2102%'
                                AND NumeroCuenta NOT LIKE '%[^0-9]%');
    INSERT ProductosFinancieros.SecuenciaCuenta (IdReglaNumeracion, UltimoNumero) VALUES (@regla, @ultimo);
END;

/* 3. Condiciones de los créditos, copiadas de CRCC */
INSERT ProductosFinancieros.SubProductoCondicion
    (IdSubProducto, MontoAperturaMinimo, SaldoMinimo, TasaInteresAnual, PeriodicidadInteres,
     CostoMantenimiento, PeriodicidadCosto, MesesInactividad, AplicaACuentasExistentes,
     VigenciaDesde, VigenciaHasta, Estado, IdSolicitud, CreadoPor)
SELECT d.IdSubProducto, o.MontoAperturaMinimo, o.SaldoMinimo, o.TasaInteresAnual, o.PeriodicidadInteres,
       o.CostoMantenimiento, o.PeriodicidadCosto, o.MesesInactividad, o.AplicaACuentasExistentes,
       @hoy, NULL, 'Vigente', NULL, NULL
FROM ProductosFinancieros.SubProducto d
CROSS JOIN (SELECT TOP (1) c.* FROM ProductosFinancieros.SubProductoCondicion c
            JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto = c.IdSubProducto
            WHERE s.CodigoSubProducto = 'CRCC' AND c.Estado = 'Vigente'
            ORDER BY c.VigenciaDesde DESC) o
WHERE d.CodigoSubProducto IN ('CRHP', 'CRHC', 'CRCE')
  AND NOT EXISTS (SELECT 1 FROM ProductosFinancieros.SubProductoCondicion x
                  WHERE x.IdSubProducto = d.IdSubProducto AND x.Estado IN ('Vigente', 'Programada')
                    AND (x.VigenciaHasta IS NULL OR x.VigenciaHasta >= @hoy));

COMMIT TRANSACTION;
