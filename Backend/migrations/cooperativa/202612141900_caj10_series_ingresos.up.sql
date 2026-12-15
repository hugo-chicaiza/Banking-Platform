/* CAJ-10 / E7-10 · Series de billetes en todos los ingresos de efectivo de ventanilla.

   Esquema Boveda: cambio mínimo hecho desde Caja, sin alterar ninguna otra regla de Bóveda.

   Boveda.usp_RegistrarSeriesBilletes (CAJ-10, 202612091800) solo aceptaba transacciones
   Deposito (51204). El aporte a certificados (E7-10) es un ingreso de efectivo de
   ventanilla con la misma política CAJ_SERIES_DENOMINACIONES; sin este cambio, un aporte
   con billetes que exigen serie se rechaza entero. Único cambio: la condición 51204
   acepta Deposito y Aporte_Certificado. No cambia la firma, la tabla Boveda.BilleteSerie
   ni ninguna otra validación.
   Solo reemplaza la versión 202612091800; si ya está esta versión no hace nada; ante
   cualquier otra se detiene (57712). Comprueba la huella instalada (57707).
   Idempotente. Reversión: .down.sql.

   Huellas admitidas (SHA-256 de la definición sin CR). Una importación BACPAC vuelve a
   escribir los módulos sin el salto de línea final (después de END;): el texto restante
   es idéntico byte a byte, así que cada versión tiene dos huellas equivalentes.
     202612091800: F8E9BDF2… (tal como se crea) o 401CFD69… (importada por BACPAC).
     202612141900: 81F3BA72… (tal como se crea) o 20E0E36E… (importada por BACPAC). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57710, N'Confirme la base destino de las series de billetes.', 1;
IF OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes', N'P') IS NULL
    THROW 57711, N'Falta Boveda.usp_RegistrarSeriesBilletes.', 1;

DECLARE @Huella char(64) = CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2);
IF @Huella IN ('81F3BA72A43E06F3633BA9D350D5868B80F97F292F03B541AC6647380A7DD4C5',
               '20E0E36E9787151F3C3868AC0F252A8CB46063940C6A872C3BDE8AEE556B645D')
    RETURN;
IF @Huella IS NULL OR @Huella NOT IN ('F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C',
                                      '401CFD69A16302595B035BF7943B6E2FE9B8B1201D97451EC541AB7D18C320CA')
    THROW 57712, N'usp_RegistrarSeriesBilletes no es la versión 202612091800: revise su definición antes de reemplazarla.', 1;

BEGIN TRANSACTION;
EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE Boveda.usp_RegistrarSeriesBilletes
    @IdTransaccion      bigint,
    @IdDenominacion     int,
    @CantidadDeclarada  int,
    @SeriesJson         nvarchar(max)           -- ["AB12345678", "AB12345679", ...]
AS
BEGIN
    /* CAJ10_SERIES_INGRESOS (202612141900): admite los ingresos de efectivo de ventanilla
       (Deposito y Aporte_Certificado, E7-10); el cobro de crédito en efectivo es un Deposito.
       CAJ10_SERIES_PARAMETRIZADAS (202612091800).
       Sin valores faciales fijos: la denominación debe ser un billete activo de
       Catalogo.Denominacion y figurar en CAJ_SERIES_DENOMINACIONES vigente para la fecha
       de la operación y la agencia de su jornada (la agencia prevalece sobre el global,
       la misma precedencia que parametros.general._vigente). */
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @Tipo varchar(30), @EstadoTx varchar(12), @MontoTx decimal(18,2);
    DECLARE @Fecha date, @Agencia char(3);
    DECLARE @Valor decimal(10,2), @Pieza varchar(10), @EstadoDen char(1);
    DECLARE @Politica nvarchar(500), @TotalJson int, @YaRegistrado decimal(18,2);
    DECLARE @IdMovimiento bigint, @EnDesglose int, @SeriesPrevias int;
    DECLARE @Series TABLE (NumeroSerie varchar(20) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL PRIMARY KEY);

    IF @CantidadDeclarada IS NULL OR @CantidadDeclarada <= 0 THROW 51201, N''La cantidad declarada debe ser mayor a 0.'', 1;
    IF @SeriesJson IS NULL OR ISJSON(@SeriesJson) <> 1      THROW 51202, N''Las series deben enviarse como un arreglo JSON de textos.'', 1;

    SELECT @Tipo = t.TipoTransaccion, @EstadoTx = t.Estado, @MontoTx = t.Monto,
           @Fecha = CONVERT(date, t.FechaHoraSistema), @Agencia = COALESCE(j.IdAgencia, t.IdAgencia)
    FROM Transacciones.Transaccion t WITH (UPDLOCK, HOLDLOCK)
    LEFT JOIN Caja.JornadasCaja j ON j.IdJornadaCaja = t.IdJornadaCaja
    WHERE t.IdTransaccion = @IdTransaccion;
    IF @Tipo IS NULL                                  THROW 51203, N''La transacción no existe.'', 1;
    IF @Tipo NOT IN (''Deposito'', ''Aporte_Certificado'') THROW 51204, N''Solo se registran series en ingresos de efectivo de ventanilla: depósito o aporte.'', 1;
    IF @EstadoTx NOT IN (''Completada'', ''Pendiente'')   THROW 51205, N''La transacción está rechazada o reversada.'', 1;

    SELECT @Valor = Valor, @Pieza = TipoPieza, @EstadoDen = Estado FROM Catalogo.Denominacion WHERE IdDenominacion = @IdDenominacion;
    IF @Valor IS NULL OR @Pieza <> ''Billete'' OR @EstadoDen <> ''A''
        THROW 51206, N''La denominación debe ser un billete activo del catálogo.'', 1;

    SELECT TOP (1) @Politica = v.Valor
    FROM Parametros.ParametroValor v
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = ''CAJ_SERIES_DENOMINACIONES'' AND p.Estado = ''A'' AND v.Estado = ''A''
      AND v.VigenciaDesde <= @Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Fecha)
      AND (v.IdAgencia = @Agencia OR v.IdAgencia IS NULL)
    ORDER BY CASE WHEN v.IdAgencia IS NULL THEN 0 ELSE 1 END DESC, v.VigenciaDesde DESC;
    IF @Politica IS NULL
        THROW 51213, N''La política vigente no exige registrar series de esa denominación.'', 1;
    -- Lista JSON de textos; cada uno, un valor facial positivo de hasta dos decimales que
    -- corresponde a un billete activo del catálogo.
    IF ISJSON(@Politica) <> 1 OR LEFT(LTRIM(@Politica), 1) <> N''[''
       OR EXISTS (
            SELECT 1 FROM OPENJSON(@Politica) e
            WHERE e.type <> 1
               OR e.value COLLATE Latin1_General_100_BIN2 LIKE N''%[^0-9.]%''
               OR TRY_CONVERT(decimal(10,2), e.value) IS NULL
               OR TRY_CONVERT(decimal(10,2), e.value) <> TRY_CONVERT(decimal(18,6), e.value)
               OR TRY_CONVERT(decimal(10,2), e.value) <= 0
               OR NOT EXISTS (SELECT 1 FROM Catalogo.Denominacion d
                              WHERE d.TipoPieza = ''Billete'' AND d.Estado = ''A''
                                AND d.Valor = TRY_CONVERT(decimal(10,2), e.value)))
        THROW 51212, N''CAJ_SERIES_DENOMINACIONES debe listar billetes activos del catálogo.'', 1;
    IF NOT EXISTS (SELECT 1 FROM OPENJSON(@Politica) e WHERE TRY_CONVERT(decimal(10,2), e.value) = @Valor)
        THROW 51213, N''La política vigente no exige registrar series de esa denominación.'', 1;

    SELECT @TotalJson = COUNT(*) FROM OPENJSON(@SeriesJson);
    IF EXISTS (SELECT 1 FROM OPENJSON(@SeriesJson) WHERE type <> 1 OR LEN(LTRIM(RTRIM(value))) = 0 OR LEN(LTRIM(RTRIM(value))) > 20)
        THROW 51207, N''Cada serie debe ser un texto no vacío de hasta 20 caracteres.'', 1;
    IF EXISTS (SELECT UPPER(LTRIM(RTRIM(value))) COLLATE SQL_Latin1_General_CP1_CI_AS FROM OPENJSON(@SeriesJson)
               GROUP BY UPPER(LTRIM(RTRIM(value))) COLLATE SQL_Latin1_General_CP1_CI_AS HAVING COUNT(*) > 1)
        THROW 51208, N''Hay series repetidas en la lista.'', 1;
    IF EXISTS (SELECT 1 FROM OPENJSON(@SeriesJson) j JOIN Boveda.BilleteSerie b WITH (UPDLOCK, HOLDLOCK)
                 ON b.IdTransaccion = @IdTransaccion AND b.NumeroSerie = LTRIM(RTRIM(j.value)) COLLATE SQL_Latin1_General_CP1_CI_AS)
        THROW 51211, N''Alguna de las series ya está registrada para esta transacción.'', 1;
    IF @TotalJson <> @CantidadDeclarada
        THROW 51209, N''La cantidad de series registradas no coincide con la cantidad de billetes declarada por el cajero.'', 1;

    -- Inventario: con desglose del depósito (E7-08), las series de una denominación no
    -- superan los billetes de esa denominación que entraron a la caja.
    SELECT @IdMovimiento = IdMovimientoCaja FROM Caja.MovimientosCaja WHERE IdTransaccion = @IdTransaccion;
    IF @IdMovimiento IS NOT NULL
       AND EXISTS (SELECT 1 FROM Caja.MovimientoCajaDenominacion WHERE IdMovimientoCaja = @IdMovimiento)
    BEGIN
        SELECT @EnDesglose = ISNULL(SUM(Cantidad), 0) FROM Caja.MovimientoCajaDenominacion
        WHERE IdMovimientoCaja = @IdMovimiento AND IdDenominacion = @IdDenominacion;
        SELECT @SeriesPrevias = COUNT(*) FROM Boveda.BilleteSerie
        WHERE IdTransaccion = @IdTransaccion AND IdDenominacion = @IdDenominacion;
        IF @SeriesPrevias + @CantidadDeclarada > @EnDesglose
            THROW 51214, N''Las series superan los billetes de esa denominación en el depósito.'', 1;
    END;

    INSERT INTO @Series (NumeroSerie) SELECT LTRIM(RTRIM(value)) FROM OPENJSON(@SeriesJson);
    SELECT @YaRegistrado = ISNULL(SUM(d.Valor), 0) FROM Boveda.BilleteSerie b JOIN Catalogo.Denominacion d ON d.IdDenominacion = b.IdDenominacion
    WHERE b.IdTransaccion = @IdTransaccion;
    IF @YaRegistrado + (@CantidadDeclarada * @Valor) > @MontoTx
        THROW 51210, N''El valor de los billetes registrados supera el monto de la transacción.'', 1;
    INSERT INTO Boveda.BilleteSerie (IdTransaccion, NumeroSerie, IdDenominacion)
    SELECT @IdTransaccion, s.NumeroSerie, @IdDenominacion FROM @Series s;
END;
';
IF CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2) <> '81F3BA72A43E06F3633BA9D350D5868B80F97F292F03B541AC6647380A7DD4C5'
    THROW 57707, N'La definición instalada no coincide con la del repositorio.', 1;
COMMIT TRANSACTION;
