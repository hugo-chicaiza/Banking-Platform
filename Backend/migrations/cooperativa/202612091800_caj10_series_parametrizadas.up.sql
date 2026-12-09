/* CAJ-10 / E7-03 · Series de billetes según CAJ_SERIES_DENOMINACIONES.

   Boveda.usp_RegistrarSeriesBilletes aceptaba solo billetes de 50 y 100 escritos en el
   código, aunque CAJ_SERIES_DENOMINACIONES (202612021300) decide qué billetes exigen serie.
   Esta versión no tiene valores faciales fijos:
   - La denominación debe ser un billete activo de Catalogo.Denominacion (51206).
   - Debe figurar en CAJ_SERIES_DENOMINACIONES vigente para la fecha de la operación y la
     agencia de su jornada; sin valor vigente no se registran series (51213).
   - Una lista que no corresponda a billetes activos falla cerrado (51212).
   - Con desglose del depósito (E7-08, 202612031630), las series de una denominación no
     superan sus billetes (51214).
   La firma no cambia. Solo reemplaza definiciones reconocidas por su SHA-256 (texto sin CR,
   tal como lo guarda SQL Server):
   - 8002F5A2… original de Azure (50 y 100 fijos).
   - 3FD641B5… la misma lógica; solo cambia el encabezado, [Boveda].[usp_…] entre corchetes,
     porque el laboratorio se creó con un script generado por SSMS.
   Cualquier otra, aunque contenga los valores fijos, se deja intacta (57712). Si ya está esta
   versión (F8E9BDF2…), no hace nada. Guarda en la propiedad extendida CAJ10_DefinicionAnterior
   la huella reemplazada, para que .down.sql restaure exactamente esa definición, y comprueba
   la huella instalada antes de confirmar (57707).
   Idempotente. Reversión: .down.sql restaura la versión anterior (solo fuera de producción). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57710, N'Confirme la base destino de las series de billetes.', 1;
IF OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes', N'P') IS NULL
   OR OBJECT_ID(N'Boveda.BilleteSerie', N'U') IS NULL
   OR OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U') IS NULL
   OR NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_SERIES_DENOMINACIONES')
    THROW 57711, N'Faltan objetos previos: BilleteSerie, 202612031630 (detalle de Caja) o 202612021300 (CAJ_SERIES_DENOMINACIONES).', 1;

DECLARE @Huella char(64) = CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2);
IF @Huella = 'F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C'
    RETURN;
IF @Huella IS NULL OR @Huella NOT IN ('8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624',
                                      '3FD641B5B6DD215DA2FBC71435B1F3E20686518E37AEC81B630D263788D351C9')
    THROW 57712, N'usp_RegistrarSeriesBilletes no es una versión reconocida: revise su definición antes de reemplazarla.', 1;

BEGIN TRANSACTION;
EXEC sys.sp_executesql N'CREATE OR ALTER PROCEDURE Boveda.usp_RegistrarSeriesBilletes
    @IdTransaccion      bigint,
    @IdDenominacion     int,
    @CantidadDeclarada  int,
    @SeriesJson         nvarchar(max)           -- ["AB12345678", "AB12345679", ...]
AS
BEGIN
    /* CAJ10_SERIES_PARAMETRIZADAS (202612091800).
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
    IF @Tipo <> ''Deposito''                            THROW 51204, N''Solo se registran series en transacciones de tipo Deposito.'', 1;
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
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2) <> 'F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C'
    THROW 57707, N'La definición instalada no coincide con la del repositorio.', 1;
IF EXISTS (SELECT 1 FROM sys.extended_properties
           WHERE class = 1 AND minor_id = 0 AND name = N'CAJ10_DefinicionAnterior'
             AND major_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))
    EXEC sys.sp_dropextendedproperty @name = N'CAJ10_DefinicionAnterior', @level0type = N'SCHEMA', @level0name = N'Boveda',
    @level1type = N'PROCEDURE', @level1name = N'usp_RegistrarSeriesBilletes';
EXEC sys.sp_addextendedproperty @name = N'CAJ10_DefinicionAnterior', @level0type = N'SCHEMA', @level0name = N'Boveda',
    @level1type = N'PROCEDURE', @level1name = N'usp_RegistrarSeriesBilletes',
    @value = @Huella;
COMMIT TRANSACTION;
