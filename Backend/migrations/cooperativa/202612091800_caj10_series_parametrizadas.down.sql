/* Reversión de 202612091800_caj10_series_parametrizadas: restaura EXACTAMENTE la definición
   que reemplazó la migración, según la propiedad extendida CAJ10_DefinicionAnterior:
   - 8002F5A2… original de Azure: encabezado Boveda.usp_RegistrarSeriesBilletes y sin salto
     de línea después del END final.
   - 3FD641B5… laboratorio: el mismo texto con [Boveda].[usp_RegistrarSeriesBilletes] y un
     salto de línea final (script generado por SSMS). Ambas tienen la misma lógica.
   Comprueba la huella restaurada antes de confirmar (57709). Si ya está la original, no hace
   nada; ante cualquier otra definición se detiene sin tocarla (57705, 57708).
   Solo fuera de producción. No borra series registradas. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57713, N'Confirme la base destino de la reversión de series.', 1;
DECLARE @Huella char(64) = CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2);
IF @Huella IN ('8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624',
               '3FD641B5B6DD215DA2FBC71435B1F3E20686518E37AEC81B630D263788D351C9')
    RETURN;
IF @Huella IS NULL OR @Huella <> 'F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C'
    THROW 57705, N'usp_RegistrarSeriesBilletes no es la versión de 202612091800: no se revierte.', 1;
DECLARE @Anterior char(64) = (
    SELECT CONVERT(char(64), value) FROM sys.extended_properties
    WHERE class = 1 AND minor_id = 0 AND name = N'CAJ10_DefinicionAnterior'
      AND major_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'));
IF @Anterior IS NULL OR @Anterior NOT IN ('8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624',
                                          '3FD641B5B6DD215DA2FBC71435B1F3E20686518E37AEC81B630D263788D351C9')
    THROW 57708, N'No consta qué definición reemplazó 202612091800: no se revierte.', 1;

DECLARE @Azure bit = CASE WHEN @Anterior = '8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624' THEN 1 ELSE 0 END;
DECLARE @Sql nvarchar(max) = N'CREATE OR ALTER PROCEDURE '
    + CASE @Azure WHEN 1 THEN N'Boveda.usp_RegistrarSeriesBilletes'
                  ELSE N'[Boveda].[usp_RegistrarSeriesBilletes]' END;
SET @Sql += N'
    @IdTransaccion      bigint,
    @IdDenominacion     int,
    @CantidadDeclarada  int,
    @SeriesJson         nvarchar(max)           -- ["AB12345678", "AB12345679", ...]
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @Tipo varchar(30), @EstadoTx varchar(12), @MontoTx decimal(18,2);
    DECLARE @Valor decimal(10,2), @Pieza varchar(10), @EstadoDen char(1);
    DECLARE @TotalJson int, @YaRegistrado decimal(18,2);
    DECLARE @Series TABLE (NumeroSerie varchar(20) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL PRIMARY KEY);

    IF @CantidadDeclarada IS NULL OR @CantidadDeclarada <= 0 THROW 51201, N''La cantidad declarada debe ser mayor a 0.'', 1;
    IF @SeriesJson IS NULL OR ISJSON(@SeriesJson) <> 1      THROW 51202, N''Las series deben enviarse como un arreglo JSON de textos.'', 1;
    SELECT @Tipo = TipoTransaccion, @EstadoTx = Estado, @MontoTx = Monto FROM Transacciones.Transaccion WHERE IdTransaccion = @IdTransaccion;
    IF @Tipo IS NULL                                  THROW 51203, N''La transacción no existe.'', 1;
    IF @Tipo <> ''Deposito''                            THROW 51204, N''Solo se registran series en transacciones de tipo Deposito.'', 1;
    IF @EstadoTx NOT IN (''Completada'', ''Pendiente'')   THROW 51205, N''La transacción está rechazada o reversada.'', 1;
    SELECT @Valor = Valor, @Pieza = TipoPieza, @EstadoDen = Estado FROM Catalogo.Denominacion WHERE IdDenominacion = @IdDenominacion;
    IF @Valor IS NULL OR @Pieza <> ''Billete'' OR @Valor NOT IN (50.00, 100.00) OR @EstadoDen <> ''A''
        THROW 51206, N''La denominación debe ser un billete activo de $50 o $100.'', 1;
    SELECT @TotalJson = COUNT(*) FROM OPENJSON(@SeriesJson);
    IF EXISTS (SELECT 1 FROM OPENJSON(@SeriesJson) WHERE type <> 1 OR LEN(LTRIM(RTRIM(value))) = 0 OR LEN(LTRIM(RTRIM(value))) > 20)
        THROW 51207, N''Cada serie debe ser un texto no vacío de hasta 20 caracteres.'', 1;
    IF EXISTS (SELECT UPPER(LTRIM(RTRIM(value))) COLLATE SQL_Latin1_General_CP1_CI_AS FROM OPENJSON(@SeriesJson)
               GROUP BY UPPER(LTRIM(RTRIM(value))) COLLATE SQL_Latin1_General_CP1_CI_AS HAVING COUNT(*) > 1)
        THROW 51208, N''Hay series repetidas en la lista.'', 1;
    IF EXISTS (SELECT 1 FROM OPENJSON(@SeriesJson) j JOIN Boveda.BilleteSerie b
                 ON b.IdTransaccion = @IdTransaccion AND b.NumeroSerie = LTRIM(RTRIM(j.value)) COLLATE SQL_Latin1_General_CP1_CI_AS)
        THROW 51211, N''Alguna de las series ya está registrada para esta transacción.'', 1;
    IF @TotalJson <> @CantidadDeclarada
        THROW 51209, N''La cantidad de series registradas no coincide con la cantidad de billetes declarada por el cajero.'', 1;
    INSERT INTO @Series (NumeroSerie) SELECT LTRIM(RTRIM(value)) FROM OPENJSON(@SeriesJson);
    SELECT @YaRegistrado = ISNULL(SUM(d.Valor), 0) FROM Boveda.BilleteSerie b JOIN Catalogo.Denominacion d ON d.IdDenominacion = b.IdDenominacion
    WHERE b.IdTransaccion = @IdTransaccion;
    IF @YaRegistrado + (@CantidadDeclarada * @Valor) > @MontoTx
        THROW 51210, N''El valor de los billetes registrados supera el monto de la transacción.'', 1;
    INSERT INTO Boveda.BilleteSerie (IdTransaccion, NumeroSerie, IdDenominacion)
    SELECT @IdTransaccion, s.NumeroSerie, @IdDenominacion FROM @Series s;
END;';
IF @Azure = 0
    SET @Sql += NCHAR(10);

BEGIN TRANSACTION;
EXEC sys.sp_executesql @Sql;
EXEC sys.sp_dropextendedproperty @name = N'CAJ10_DefinicionAnterior', @level0type = N'SCHEMA', @level0name = N'Boveda',
    @level1type = N'PROCEDURE', @level1name = N'usp_RegistrarSeriesBilletes';
IF CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
    REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')), NCHAR(13), N''))), 2) <> @Anterior
    THROW 57709, N'La definición restaurada no coincide con la original.', 1;
COMMIT TRANSACTION;
