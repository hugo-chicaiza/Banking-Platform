/* E7-01 · usp_AutorizarOperacion: tres capas por fecha contable, cliente presente y SIS.
   Autorizado solo para el laboratorio local; en Azure requiere autorización expresa (SP
   compartido). Consumidores (todos por transacciones/repository.autorizar_operacion): núcleo
   E7 (ventanilla, SIS, prevalidación), ATM prevalidación de retiro, ATM consulta de saldo y
   ATM transferencias. Ningún objeto SQL lo invoca.

   Compatibilidad: los parámetros nuevos son opcionales. Con sus valores por omisión el
   resultado es idéntico al de la versión anterior (202612011500).
   - @IdFechaContable: cupos de día y mes por fecha contable (no por día calendario).
   - @AplicarLimiteInstitucional, @GruposLimite (JSON de GrupoID), @IdAgenciaLimite: capa
     institucional E1-11 (Parametros.LimiteOperacion), con la misma precedencia que
     cuentas.repository.limite_institucional. Devuelve @RequiereAprobacion.
   - @IdClientePresentante: en débitos, titular y presentante deben estar Activo. Que el
     presentante sea titular o autorizado vigente lo decide E6-01 en la aplicación.
   - Canal SIS (sin jornada) con el tipo permitido en TipoTransaccionCanal: sin cupos de
     producto, cuenta ni institución. Fondos, saldo mínimo, restricciones y estado se aplican.
   - @CapaLimite: INSTITUCION, CUENTA o SUBPRODUCTO cuando la respuesta es 61 o 65. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57446, 'Confirme la base destino del autorizador de E7-01.', 1;

-- El autorizador consulta el catálogo por canal (202612011400) en cada llamada.
IF OBJECT_ID(N'Transacciones.TipoTransaccionCanal', N'U') IS NULL
    THROW 57446, 'Falta Transacciones.TipoTransaccionCanal (202612011400).', 1;
DECLARE @actual nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion', N'P'));
IF @actual IS NULL THROW 57446, 'Falta el autorizador institucional.', 1;
IF CHARINDEX(N'E7401_AUTORIZADOR_CAPAS', @actual) = 0
BEGIN
    -- Solo se reemplaza la versión conocida (lógica de 202612011500 sobre la de Azure).
    IF NOT EXISTS (SELECT 1 FROM sys.parameters WHERE object_id = OBJECT_ID(N'Transacciones.usp_AutorizarOperacion') AND name = N'@ComisionAplicada')
       OR CHARINDEX(N'FROM Canal.fn_CupoVigenteFecha(@IdCuenta, @IdCanal, @Dia)', @actual) = 0
       OR CHARINDEX(N'r.TipoRestriccion=''SALDO_MINIMO''', @actual) = 0
       OR CHARINDEX(N'SET @CodigoRespuesta = ''65''', @actual) = 0
       OR CHARINDEX(N'IF @Naturaleza IN (''D'',''C'') OR @Comision > 0', @actual) = 0
        THROW 57446, 'La definicion del autorizador requiere conciliacion.', 1;

    EXEC sys.sp_executesql N'
CREATE OR ALTER PROCEDURE Transacciones.usp_AutorizarOperacion
    @IdCuenta int, @IdCanal int, @TipoTransaccion varchar(30), @Monto decimal(18,2),
    @FechaHora datetime2 = NULL,
    @CodigoRespuesta char(2) OUTPUT, @Mensaje nvarchar(300) OUTPUT, @Comision decimal(18,2) = NULL OUTPUT,
    @ComisionAplicada decimal(18,2) = NULL,
    @IdFechaContable int = NULL,
    @IdClientePresentante int = NULL,
    @AplicarLimiteInstitucional bit = 0,
    @GruposLimite nvarchar(400) = NULL,
    @IdAgenciaLimite char(3) = NULL,
    @RequiereAprobacion bit = NULL OUTPUT,
    @CapaLimite varchar(12) = NULL OUTPUT
AS
/* E7401_AUTORIZADOR_CAPAS. Decide si una operación se puede registrar, antes de registrarla:
     00 aprobada; 05 no aprobar (cuenta, cliente o restricción); 51 fondos insuficientes;
     61 excede un límite de monto; 65 excede el límite de frecuencia.
   Capas: institución (E1-11, opcional) → subproducto y cuenta (fn_CupoVigenteFecha).
   Restricciones de ProductoRestriccion y comisiones de fn_CalcularComision (TR-04). */
BEGIN
    SET NOCOUNT ON;
    DECLARE @Estado varchar(10), @Saldo decimal(18,2), @Retenido decimal(18,2), @IdSub int,
            @Apertura datetime2, @Naturaleza char(1), @Titular int;
    DECLARE @CupoDia decimal(18,2), @CupoMes decimal(18,2), @MaxTx decimal(18,2),
            @MaxCant smallint, @Origen varchar(12);
    DECLARE @UsadoDia decimal(18,2), @UsadoMes decimal(18,2), @CantDia int, @Dia date,
            @Restriccion nvarchar(250), @InicioMes date, @Sistema bit = 0;
    SET @FechaHora = ISNULL(@FechaHora, CAST(SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time'' AS datetime2));
    SET @Dia = CAST(@FechaHora AS date);
    IF @IdFechaContable IS NOT NULL
    BEGIN
        SELECT @Dia = Fecha FROM Contabilidad.FechaContable WHERE IdFechaContable = @IdFechaContable;
        IF @@ROWCOUNT = 0 THROW 57446, ''Fecha contable inexistente.'', 1;
    END;
    SET @InicioMes = DATEFROMPARTS(YEAR(@Dia), MONTH(@Dia), 1);
    SET @CodigoRespuesta = ''00''; SET @Mensaje = N''Aprobada''; SET @RequiereAprobacion = 0; SET @CapaLimite = NULL;

    SELECT @Naturaleza = Naturaleza FROM Transacciones.TipoTransaccion WHERE CodigoTipo = @TipoTransaccion AND Estado = ''A'';
    SELECT @Estado = Estado, @Saldo = Saldo, @Retenido = SaldoRetenido, @IdSub = IdSubProducto,
           @Apertura = FechaApertura, @Titular = IdCliente
    FROM Cuentas.Cuenta WHERE IdCuenta = @IdCuenta;
    IF @Estado IS NULL BEGIN SET @CodigoRespuesta = ''14''; SET @Mensaje = N''La cuenta no existe.''; RETURN; END;

    -- Procesos internos: canal SIS sin jornada y tipo permitido para SIS en el catálogo.
    IF EXISTS (SELECT 1 FROM Canal.Canal c
               JOIN Transacciones.TipoTransaccionCanal t ON t.IdCanal = c.IdCanal
               WHERE c.IdCanal = @IdCanal AND c.CodigoCanal = ''SIS'' AND c.Estado = ''A''
                 AND c.RequiereJornadaCaja = 0 AND t.CodigoTipo = @TipoTransaccion AND t.Permitido = 1)
        SET @Sistema = 1;

    -- Cliente presente (débitos): titular y quien opera deben estar Activo.
    IF @IdClientePresentante IS NOT NULL AND @Naturaleza = ''D''
       AND EXISTS (SELECT 1 FROM Clientes.Cliente
                   WHERE IdCliente IN (@Titular, @IdClientePresentante) AND Estado <> ''Activo''
                   UNION ALL
                   SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM Clientes.Cliente WHERE IdCliente = @IdClientePresentante))
    BEGIN SET @CodigoRespuesta = ''05''; SET @Mensaje = N''El cliente no está habilitado.''; RETURN; END;

    IF @ComisionAplicada IS NULL
        SELECT @Comision = ISNULL(SUM(MontoComision), 0) FROM Transacciones.fn_CalcularComision(@TipoTransaccion, @IdCanal, @Monto, @Dia);
    ELSE BEGIN
        IF @ComisionAplicada < 0 THROW 57351, ''Comision aplicada invalida.'', 1;
        SET @Comision = @ComisionAplicada;
    END;

    -- Capa institucional (E1-11): máximo por operación y diario; umbral de segunda persona.
    IF @AplicarLimiteInstitucional = 1 AND @Sistema = 0 AND @Naturaleza IN (''D'',''C'')
       AND OBJECT_ID(N''Parametros.LimiteOperacion'', N''U'') IS NOT NULL
    BEGIN
        DECLARE @LimOperacion decimal(18,2), @LimDiario decimal(18,2), @LimAprobacion decimal(18,2), @Hay bit = 0;
        EXEC sys.sp_executesql N''
            SELECT TOP (1) @op = MontoMaximoOperacion, @dia = MontoMaximoDiario,
                           @apr = MontoRequiereAprobacion, @hay = 1
            FROM Parametros.LimiteOperacion WITH (HOLDLOCK)
            WHERE CodigoTipoTransaccion = @tipo AND IdCanal = @canal AND Estado = ''''A''''
              AND (GrupoID IS NULL OR GrupoID IN (SELECT CONVERT(int, value) FROM OPENJSON(@grupos)))
              AND (IdAgencia IS NULL OR IdAgencia = @agencia)
              AND VigenciaDesde <= @fecha AND (VigenciaHasta IS NULL OR VigenciaHasta >= @fecha)
            ORDER BY CASE WHEN IdAgencia IS NULL THEN 0 ELSE 2 END
                   + CASE WHEN GrupoID IS NULL THEN 0 ELSE 1 END DESC,
                     VigenciaDesde DESC, IdLimiteOperacion DESC'',
            N''@tipo varchar(30), @canal int, @grupos nvarchar(400), @agencia char(3), @fecha date,
               @op decimal(18,2) OUTPUT, @dia decimal(18,2) OUTPUT, @apr decimal(18,2) OUTPUT, @hay bit OUTPUT'',
            @tipo = @TipoTransaccion, @canal = @IdCanal, @grupos = @GruposLimite,
            @agencia = @IdAgenciaLimite, @fecha = @Dia,
            @op = @LimOperacion OUTPUT, @dia = @LimDiario OUTPUT, @apr = @LimAprobacion OUTPUT, @hay = @Hay OUTPUT;
        IF @Hay = 1
        BEGIN
            IF @LimOperacion IS NOT NULL AND @Monto > @LimOperacion
            BEGIN SET @CodigoRespuesta = ''61''; SET @CapaLimite = ''INSTITUCION'';
                  SET @Mensaje = N''Excede el máximo institucional por operación.''; RETURN; END;
            IF @LimDiario IS NOT NULL
            BEGIN
                DECLARE @UsadoInst decimal(18,2);
                SELECT @UsadoInst = ISNULL(SUM(t.Monto), 0)
                FROM Transacciones.Transaccion t
                WHERE t.IdCuenta = @IdCuenta AND t.IdCanal = @IdCanal AND t.TipoTransaccion = @TipoTransaccion
                  AND t.Estado = ''Completada'' AND t.TipoOperacion = ''Normal''
                  AND ((@IdFechaContable IS NOT NULL AND t.IdFechaContable = @IdFechaContable)
                    OR (@IdFechaContable IS NULL AND t.FechaHoraSistema >= @Dia AND t.FechaHoraSistema < DATEADD(day, 1, @Dia)));
                IF @UsadoInst + @Monto > @LimDiario
                BEGIN SET @CodigoRespuesta = ''61''; SET @CapaLimite = ''INSTITUCION'';
                      SET @Mensaje = N''Excede el máximo diario institucional.''; RETURN; END;
            END;
            IF @LimAprobacion IS NOT NULL AND @Monto >= @LimAprobacion SET @RequiereAprobacion = 1;
        END;
    END;

    -- E3-03: restricciones por tipo y fin inclusivo, sin confundir retiros y transferencias.
    SELECT TOP(1) @Restriccion=r.Descripcion
    FROM ProductosFinancieros.ProductoRestriccion r
    WHERE r.IdSubProducto=@IdSub AND r.Estado=''A'' AND r.VigenciaDesde<=@Dia
      AND (r.VigenciaHasta IS NULL OR r.VigenciaHasta>=@Dia)
      AND (
        (r.TipoRestriccion=''SIN_RETIROS'' AND @TipoTransaccion=''Retiro''
          AND (r.Dias IS NULL OR DATEDIFF(day,@Apertura,@FechaHora)<r.Dias))
        OR (r.TipoRestriccion=''SIN_RETIROS_DIAS'' AND @TipoTransaccion=''Retiro'' AND DATEDIFF(day,@Apertura,@FechaHora)<r.Dias)
        OR (r.TipoRestriccion=''SIN_TRANSFERENCIAS_SALIDA'' AND @TipoTransaccion=''Transferencia_Enviada'')
        OR (r.TipoRestriccion=''SALDO_MINIMO'' AND (@Naturaleza=''D'' OR @Comision>0)
          AND @Saldo-ISNULL(CASE WHEN @Naturaleza=''D'' THEN @Monto END,0)-@Comision<r.Monto)
        OR (r.TipoRestriccion=''SALDO_MAXIMO'' AND @Naturaleza=''C'' AND @Saldo+@Monto-@Comision>r.Monto)
      );
    IF @Restriccion IS NOT NULL
    BEGIN SET @CodigoRespuesta=''05''; SET @Mensaje=CONCAT(N''Restriccion del producto: '',@Restriccion); RETURN; END;

    IF @Naturaleza = ''D'' OR @Comision > 0
    BEGIN
        IF @Estado <> ''Activa'' BEGIN SET @CodigoRespuesta = ''05''; SET @Mensaje = N''La cuenta no está activa.''; RETURN; END;
        IF @Saldo - @Retenido < ISNULL(CASE WHEN @Naturaleza = ''D'' THEN @Monto END, 0) + @Comision
        BEGIN SET @CodigoRespuesta = ''51''; SET @Mensaje = N''Fondos insuficientes.''; RETURN; END;
    END;

    -- Subproducto y cuenta: la habilitación del canal requiere techo vigente (no en SIS).
    IF (@Naturaleza IN (''D'',''C'') OR @Comision > 0) AND @Sistema = 0
    BEGIN
        SELECT @CupoDia = CupoDiario, @CupoMes = CupoMensual, @MaxTx = MontoMaxTransaccion,
               @MaxCant = MaxTransaccionesDia, @Origen = Origen
        FROM Canal.fn_CupoVigenteFecha(@IdCuenta, @IdCanal, @Dia);
        IF @CupoDia IS NULL BEGIN SET @CodigoRespuesta=''05''; SET @Mensaje=N''Canal sin cupo vigente del producto.''; RETURN; END;
    END;

    IF @Naturaleza = ''D'' AND @CupoDia IS NOT NULL
    BEGIN
        SELECT @UsadoDia = ISNULL(SUM(CASE WHEN (@IdFechaContable IS NULL AND CAST(t.FechaHoraSistema AS date) = @Dia)
                                             OR t.IdFechaContable = @IdFechaContable THEN t.Monto END), 0),
               @CantDia  = ISNULL(SUM(CASE WHEN (@IdFechaContable IS NULL AND CAST(t.FechaHoraSistema AS date) = @Dia)
                                             OR t.IdFechaContable = @IdFechaContable THEN 1 END), 0),
               @UsadoMes = ISNULL(SUM(t.Monto), 0)
        FROM Transacciones.Transaccion t
        JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
        WHERE t.IdCuenta = @IdCuenta AND t.IdCanal = @IdCanal AND t.Estado = ''Completada''
          AND t.TipoOperacion = ''Normal'' AND tt.Naturaleza = ''D''
          AND ((@IdFechaContable IS NULL AND t.FechaHoraSistema >= @InicioMes AND t.FechaHoraSistema < DATEADD(day, 1, @Dia))
            OR (@IdFechaContable IS NOT NULL AND t.IdFechaContable IN (
                    SELECT f.IdFechaContable FROM Contabilidad.FechaContable f
                    WHERE f.Fecha >= @InicioMes AND f.Fecha <= @Dia)));
        IF @Monto > @MaxTx OR @UsadoDia + @Monto > @CupoDia OR @UsadoMes + @Monto > @CupoMes
        BEGIN SET @CodigoRespuesta = ''61''; SET @CapaLimite = @Origen; SET @Mensaje = N''Excede el límite de monto.''; RETURN; END;
        IF @CantDia + 1 > @MaxCant
        BEGIN SET @CodigoRespuesta = ''65''; SET @CapaLimite = @Origen; SET @Mensaje = N''Excede el límite de frecuencia.''; RETURN; END;
    END;
END;';
END;
