/* Solo lectura. Fije alcance y fecha antes de certificar una agencia. */
SET NOCOUNT ON;
DECLARE @Organizacion varchar(64) = NULL, @Agencia char(3) = NULL;
DECLARE @Fecha date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

-- Definición y valor efectivo por agencia. Una configuración inválida no habilita.
SELECT k.Clave,p.EsSensible,p.AdmiteAgencia,p.TipoDato,p.Estado,
       v.IdAgencia,v.Valor,v.IdSolicitud,
       CASE WHEN p.TipoDato='Booleano' AND p.EsSensible=1 AND p.AdmiteAgencia=1 AND p.Estado='A'
            AND v.Valor='true' THEN 'ENCENDIDA' ELSE 'APAGADA' END AS Habilitacion
FROM (VALUES ('FUNCION_INTERBANCARIA_SALIDA'),('FUNCION_INTERBANCARIA_RECEPCION')) k(Clave)
LEFT JOIN Parametros.Parametro p ON p.Clave=k.Clave
OUTER APPLY (SELECT TOP(1) IdAgencia,Valor,IdSolicitud
    FROM Parametros.ParametroValor x
    WHERE x.IdParametro=p.IdParametro AND x.Estado='A'
      AND (x.IdAgencia=@Agencia OR x.IdAgencia IS NULL)
      AND x.VigenciaDesde<=@Fecha AND (x.VigenciaHasta IS NULL OR x.VigenciaHasta>=@Fecha)
    ORDER BY CASE WHEN x.IdAgencia IS NULL THEN 1 ELSE 0 END, x.VigenciaDesde DESC) v;

-- Hitos y configuración vigente de catálogo/canal y AC-01.
SELECT h.Hito,cfg.CodigoTipo,cfg.CodigoCanal,cfg.CodigoPlantilla,tc.Permitido,p.IdPlantillaAsiento,
       CASE WHEN @Organizacion IS NULL OR @Agencia IS NULL THEN 'INDICAR_ALCANCE'
            WHEN tipo.CodigoTipo IS NOT NULL AND tc.Permitido=1 AND p.IdTipoAsiento=t.IdTipoAsiento THEN 'REVISAR_LINEAS'
            ELSE 'CONFIGURACION_INCOMPLETA' END AS Resultado
FROM (VALUES ('I01'),('I02'),('I03'),('I04'),('I05'),('I06A'),('I06D')) h(Hito)
OUTER APPLY (SELECT TOP(1) CodigoTipo,CodigoCanal,CodigoPlantilla
    FROM Transacciones.InterbancariaConfiguracion c
    WHERE c.IdOrganizacion=@Organizacion AND c.IdAgencia=@Agencia AND c.Hito=h.Hito AND c.VigenciaDesde<=@Fecha
    ORDER BY c.VigenciaDesde DESC) cfg
LEFT JOIN Canal.Canal c ON c.CodigoCanal=cfg.CodigoCanal AND c.Estado='A'
LEFT JOIN Transacciones.TipoTransaccion tipo
    ON tipo.CodigoTipo=cfg.CodigoTipo AND tipo.Estado='A'
       AND ((h.Hito IN ('I05','I06D') AND tipo.AfectaSaldo=0)
            OR (h.Hito NOT IN ('I05','I06D') AND tipo.Naturaleza IN ('C','D')))
LEFT JOIN Transacciones.TipoTransaccionCanal tc ON tc.CodigoTipo=cfg.CodigoTipo AND tc.IdCanal=c.IdCanal
LEFT JOIN Contabilidad.TiposAsiento t ON t.Codigo=tc.CodigoTipoAsiento AND t.EsManual=0 AND t.Estado='A'
OUTER APPLY (SELECT TOP(1) p.IdPlantillaAsiento,p.IdTipoAsiento FROM Contabilidad.PlantillaAsiento p
    JOIN Contabilidad.TiposAsiento habilitado ON habilitado.IdTipoAsiento=p.IdTipoAsiento
        AND habilitado.EsManual=0 AND habilitado.Estado='A'
    WHERE p.CodigoPlantilla=cfg.CodigoPlantilla AND p.Estado=1
        AND p.VigenciaDesde<=@Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta>=@Fecha)
    ORDER BY p.VigenciaDesde DESC,p.Version DESC) p
ORDER BY h.Hito;

-- Líneas fijas y roles por resolver con el producto/cuenta real al ejecutar.
SELECT p.CodigoPlantilla,d.Orden,d.TipoMovimiento,d.OrigenCuenta,d.CodigoRol,c.CodigoCuenta,
       CASE WHEN d.OrigenCuenta<>'FIJA' THEN 'RESOLVER_POR_ROL'
            WHEN c.Estado=1 AND c.EsImputable=1 AND LEN(c.CodigoCuenta) IN (4,6,8,10)
                AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=c.IdCuentaContable)
            THEN 'IMPUTABLE' ELSE 'REVISAR' END AS Resultado
FROM Contabilidad.PlantillaAsiento p
JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento=p.IdPlantillaAsiento
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=d.IdCuentaContable
WHERE EXISTS (SELECT 1 FROM Transacciones.InterbancariaConfiguracion cfg
    WHERE cfg.IdOrganizacion=@Organizacion AND cfg.IdAgencia=@Agencia AND cfg.CodigoPlantilla=p.CodigoPlantilla
          AND cfg.VigenciaDesde<=@Fecha)
AND p.Estado=1 AND p.VigenciaDesde<=@Fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta>=@Fecha)
ORDER BY p.CodigoPlantilla,p.Version,d.Orden;

SELECT COUNT_BIG(*) AS InstitucionesActivas FROM Catalogo.InstitucionFinanciera WHERE Activa=1;
SELECT Tipo,Estado,Obligacion,COUNT_BIG(*) AS Trabajos,MIN(FechaCreacion) AS MasAntiguo
FROM Transacciones.InterbancariaTrabajo
WHERE (@Organizacion IS NULL OR IdOrganizacion=@Organizacion) AND (@Agencia IS NULL OR IdAgencia=@Agencia)
GROUP BY Tipo,Estado,Obligacion;

-- Casos para revisión o seguimiento financiero, sin incluir datos del archivo ni del beneficiario.
SELECT IdTrabajo,IdAgencia,Correlacion,Tipo,TipoObjetivo,IdObjetivo,Estado,Resultado,
       IdSolicitud,Intentos,CodigoError,ProximaUtc,VenceUtc
FROM Transacciones.InterbancariaTrabajo
WHERE (@Organizacion IS NULL OR IdOrganizacion=@Organizacion) AND (@Agencia IS NULL OR IdAgencia=@Agencia)
  AND (Estado='Revision' OR (Obligacion=1 AND Estado<>'Hecho'))
ORDER BY FechaCreacion,IdTrabajo;

-- Fase 3. Conserva la posibilidad de verificar las fases anteriores.
SELECT CASE WHEN OBJECT_ID(N'Transacciones.InterbancariaResultado',N'U') IS NULL
            THEN 'FASE_3_PENDIENTE' ELSE 'FASE_3_PRESENTE' END AS Envio;

IF OBJECT_ID(N'Transacciones.InterbancariaResultado',N'U') IS NOT NULL
BEGIN
    SELECT k.Clave,p.TipoDato,p.EsSensible,p.AdmiteAgencia,v.IdAgencia,v.Valor,v.IdSolicitud,
           CASE WHEN v.IdParametroValor IS NULL THEN 'SIN_VALOR_VIGENTE' ELSE 'VALIDAR_VALOR' END AS Resultado
    FROM (VALUES ('TIB_HORA_CORTE'),('TIB_COMISION_DEVUELVE_EN_RECHAZO')) k(Clave)
    LEFT JOIN Parametros.Parametro p ON p.Clave=k.Clave AND p.Estado='A'
    OUTER APPLY (SELECT TOP(1) IdParametroValor,IdAgencia,Valor,IdSolicitud
        FROM Parametros.ParametroValor x
        WHERE x.IdParametro=p.IdParametro AND x.Estado='A' AND x.VigenciaDesde<=@Fecha
          AND (x.VigenciaHasta IS NULL OR x.VigenciaHasta>=@Fecha)
          AND (x.IdAgencia=@Agencia OR x.IdAgencia IS NULL)
        ORDER BY CASE WHEN x.IdAgencia IS NULL THEN 1 ELSE 0 END, x.VigenciaDesde DESC) v;

    SELECT c.CodigoCuenta,a.VigenciaDesde,c.Naturaleza,c.Estado,c.EsImputable,
           CASE WHEN c.IdCuentaContable IS NULL OR c.Estado<>1 OR c.EsImputable<>1
                    OR LEN(c.CodigoCuenta) NOT IN (4,6,8,10)
                    OR EXISTS(SELECT 1 FROM Contabilidad.CuentasContables h
                              WHERE h.IdCuentaSuperior=c.IdCuentaContable)
                THEN 'REVISAR_AUXILIAR' ELSE 'VALIDAR_USO_EXCLUSIVO' END AS Resultado
    FROM (VALUES (@Organizacion,@Agencia)) k(Org,Agencia)
    LEFT JOIN Transacciones.InterbancariaAuxiliar a
      ON a.IdOrganizacion=k.Org AND a.IdAgencia=k.Agencia AND a.VigenciaDesde<=@Fecha
    LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=a.IdCuentaContable;
    SELECT COUNT_BIG(*) AS MotivosRechazoActivos FROM Catalogo.InterbancariaMotivoRechazo WHERE Activo=1;

    SELECT l.IdLote,l.FechaCorte,l.VersionFormato,l.Cantidad,l.MontoTotal,
           CONVERT(varchar(64),l.HashArchivo,2) AS Sha256,
           CASE WHEN m.Cantidad=l.Cantidad AND m.Total=l.MontoTotal THEN 'OK' ELSE 'DIFERENCIA' END AS IntegridadMiembros
    FROM Transacciones.LoteInterbancario l
    CROSS APPLY (SELECT COUNT_BIG(*) AS Cantidad,SUM(o.Principal) AS Total
                 FROM Transacciones.OrdenInterbancaria o WHERE o.IdLote=l.IdLote) m
    WHERE l.IdOrganizacion=@Organizacion AND l.IdAgencia=@Agencia AND l.Sentido='S'
    ORDER BY l.IdLote DESC;

    SELECT IdOrden,IdAgencia,Resultado,Estado,Intentos,ProximaUtc,UltimoError,Correlacion
    FROM Transacciones.InterbancariaResultado
    WHERE IdOrganizacion=@Organizacion AND IdAgencia=@Agencia AND Estado<>'Hecho'
    ORDER BY ProximaUtc,IdOrden;

    SELECT r.IdConciliacion,f.Fecha,r.IdCuentaContable,r.Cantidad,r.TotalOrdenes,r.TotalAuxiliar,r.Diferencia,r.FechaUtc,
           CASE WHEN cfg.IdCuentaContable IS NULL OR c.EsImputable<>1 OR c.Estado<>1 OR c.EsCuentaValuacion<>0
                     OR EXISTS (
                        SELECT 1 FROM Contabilidad.MovimientosContables m
                        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
                        WHERE m.IdCuentaContable=r.IdCuentaContable AND (m.IdAgencia=r.IdAgencia OR m.IdAgencia IS NULL)
                          AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND a.FechaAsiento<=f.Fecha
                          AND NOT EXISTS (
                             SELECT 1 FROM Transacciones.InterbancariaEfecto e
                             WHERE e.IdAsiento=m.IdAsientoContable AND e.IdOrganizacion=r.IdOrganizacion
                               AND e.IdAgencia=m.IdAgencia AND e.Hito IN ('I01','I02','I03')
                          )
                     ) THEN 'NO_CERTIFICABLE'
                WHEN r.Diferencia<>0 THEN 'DIFERENCIA'
                ELSE 'CUADRADA' END AS Certificacion
    FROM Transacciones.InterbancariaConciliacion r
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=r.IdFechaContable
    LEFT JOIN Transacciones.InterbancariaAuxiliar cfg ON cfg.IdOrganizacion=r.IdOrganizacion
        AND cfg.IdAgencia=r.IdAgencia AND cfg.IdCuentaContable=r.IdCuentaContable AND cfg.VigenciaDesde<=f.Fecha
    LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=cfg.IdCuentaContable
    WHERE r.IdOrganizacion=@Organizacion AND r.IdAgencia=@Agencia AND f.Fecha<=@Fecha
    ORDER BY f.Fecha DESC;

    SELECT Evento,COUNT_BIG(*) AS Cantidad,MAX(FechaUtc) AS UltimoEventoUtc
    FROM Transacciones.InterbancariaEvento
    WHERE IdOrganizacion=@Organizacion AND IdAgencia=@Agencia
      AND Evento IN ('TIB_LOTE_GENERADO','TIB_LOTE_DESCARGADO','TIB_RESULTADO_RECIBIDO',
                     'TIB_RESULTADO_FALLO','TIB_RESULTADO_REACTIVADO','TIB_RECORDATORIO_NO_ENVIADAS',
                     'TIB_COBRO_HISTORICO_REVISION')
    GROUP BY Evento;
END;

-- Recepción fase 4. Solo identificadores técnicos y totales en este verificador.
IF COL_LENGTH('Transacciones.TransferenciaRecibida','Validacion') IS NOT NULL
EXEC sys.sp_executesql N'
    SELECT p.Clave,p.EsSensible,p.AdmiteAgencia,p.ValorMinimo,p.ValorMaximo,v.Valor,v.IdAgencia
    FROM Parametros.Parametro p
    OUTER APPLY (SELECT TOP(1) x.Valor,x.IdAgencia FROM Parametros.ParametroValor x
        WHERE x.IdParametro=p.IdParametro AND x.Estado=''A''
          AND x.VigenciaDesde<=@Fecha AND (x.VigenciaHasta IS NULL OR x.VigenciaHasta>=@Fecha)
          AND (x.IdAgencia=@Agencia OR x.IdAgencia IS NULL)
        ORDER BY CASE WHEN x.IdAgencia IS NULL THEN 1 ELSE 0 END,x.VigenciaDesde DESC) v
    WHERE p.Clave IN (''TIB_ARCHIVO_MAX_BYTES'',''TIB_ARCHIVO_MAX_LINEAS'');

    SELECT l.IdLote,l.Estado,l.IdSolicitudRecepcion,l.IdFechaContable,l.VersionFormato,l.Cantidad,l.MontoTotal,
           CONVERT(varchar(64),l.HashArchivo,2) AS Sha256,
           CASE WHEN l.Cantidad=m.Cantidad AND l.MontoTotal=m.Total THEN ''OK'' ELSE ''DIFERENCIA'' END AS Integridad
    FROM Transacciones.LoteInterbancario l
    CROSS APPLY (SELECT COUNT_BIG(*) AS Cantidad,SUM(r.Monto) AS Total
                 FROM Transacciones.TransferenciaRecibida r WHERE r.IdLote=l.IdLote) m
    WHERE l.Sentido=''E'' AND l.IdOrganizacion=@Organizacion AND l.IdAgencia=@Agencia
    ORDER BY l.IdLote DESC;

    SELECT r.Estado,r.Motivo,e.Hito,COUNT_BIG(*) AS Lineas,SUM(r.Monto) AS Total
    FROM Transacciones.TransferenciaRecibida r
    LEFT JOIN Transacciones.InterbancariaEfecto e ON e.IdRecibida=r.IdRecibida AND e.Etapa=''Ingreso''
    WHERE r.IdOrganizacion=@Organizacion AND r.IdAgencia=@Agencia
    GROUP BY r.Estado,r.Motivo,e.Hito;',
    N'@Organizacion varchar(64), @Agencia char(3), @Fecha date', @Organizacion, @Agencia, @Fecha;

-- 11050505 es una cuenta candidata del criterio de la historia. Su presencia no acredita ratificación.
SELECT c.CodigoCuenta,c.EsImputable,c.Estado,c.Naturaleza,m.IdAgencia,a.Origen,COUNT_BIG(m.IdAsientoContable) AS Movimientos
FROM Contabilidad.CuentasContables c
LEFT JOIN Contabilidad.MovimientosContables m ON m.IdCuentaContable=c.IdCuentaContable
LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
WHERE c.CodigoCuenta='11050505'
GROUP BY c.CodigoCuenta,c.EsImputable,c.Estado,c.Naturaleza,m.IdAgencia,a.Origen;

IF OBJECT_ID(N'Transacciones.InterbancariaTransitoConciliacion',N'U') IS NOT NULL
EXEC sys.sp_executesql N'
    SELECT a.IdOrganizacion,a.IdAgencia,c.CodigoCuenta,a.VigenciaDesde,a.LadoIngreso,a.ReferenciaRatificacion,
           c.EsImputable,c.Estado
    FROM Transacciones.InterbancariaTransitoAuxiliar a
    JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=a.IdCuentaContable
    WHERE a.IdOrganizacion=@Org AND a.IdAgencia=@Agencia;
    SELECT r.IdResolucion,r.IdRecibida,r.Tipo,r.Estado,r.IdSolicitud,r.CodigoError,r.Correlacion,
           o.Estado AS EstadoTransferencia,e.Hito,e.IdAsiento,e.IdTransaccion
    FROM Transacciones.InterbancariaResolucion r
    JOIN Transacciones.TransferenciaRecibida o ON o.IdRecibida=r.IdRecibida
    LEFT JOIN Transacciones.InterbancariaEfecto e ON e.Correlacion=r.Correlacion AND e.IdRecibida=r.IdRecibida
    WHERE r.IdOrganizacion=@Org AND r.IdAgencia=@Agencia ORDER BY r.IdResolucion DESC;
    SELECT c.IdConciliacion,f.Fecha,c.Cantidad,c.Principal,c.SaldoAuxiliar,c.Diferencia,c.Resultado,c.Revision,
           c.Motivo,d.IdRecibida,r.Referencia AS ReferenciaOrigen,d.IdAsiento,d.Codigo
    FROM Transacciones.InterbancariaTransitoConciliacion c
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=c.IdFechaContable
    LEFT JOIN Transacciones.InterbancariaTransitoDiferencia d ON d.IdConciliacion=c.IdConciliacion
    LEFT JOIN Transacciones.TransferenciaRecibida r ON r.IdRecibida=d.IdRecibida
    WHERE c.IdOrganizacion=@Org AND c.IdAgencia=@Agencia AND f.Fecha<=@Fecha
    ORDER BY f.Fecha DESC,c.IdConciliacion,d.IdDiferencia;',
    N'@Org varchar(64), @Agencia char(3), @Fecha date', @Organizacion, @Agencia, @Fecha;
