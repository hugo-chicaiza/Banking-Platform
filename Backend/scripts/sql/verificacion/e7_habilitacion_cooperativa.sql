/* E7 · Matriz de habilitación: estado del ambiente (solo lectura).
   Ejecutar en SSMS sobre CooperativaDB del servidor a verificar (p. ej. enquohub1).
   Solo SELECT: no crea, modifica ni borra nada. Guardar los diez resultados como evidencia
   en docs/E7-matriz-habilitacion.md.
     1 Migraciones de E7 (y E0-08) por marcador
     2 Banderas de función
     3 Catálogo de ventanilla (VENT)
     4 Configuración contable (plantillas, cuentas hoja, reglas de bóveda)
     5 Tipos de movimiento de caja
     6 Parámetros de E7 y E0-08 con su valor vigente
     7 Límites de operación de ventanilla vigentes
     8 Liquidaciones de aportes aprobadas (control del reverso de E7-10)
     9 Tope de reintentos de E0-08
    10 Comprobantes de E0-08 de los últimos 30 días (cruzar con SeguridadDB) */
SET NOCOUNT ON;
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;

/* 1 · Migraciones: un marcador por migración que crea cada historia. */
SELECT Historia, Migracion, CASE WHEN Presente = 1 THEN 'Aplicada' ELSE 'Pendiente' END AS Estado
FROM (VALUES
    ('E7-07', '202611301900_comprobante_impresion',
        CASE WHEN OBJECT_ID(N'Transacciones.ComprobanteImpresion', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-03', '202612021200_e703_transaccion_persona',
        CASE WHEN OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-05', '202612011450_e705_trazabilidad_comision',
        CASE WHEN COL_LENGTH(N'Transacciones.TransaccionComision', N'IdTransaccionCobro') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-05', '202612081800_e705_impuesto_comision',
        CASE WHEN COL_LENGTH(N'Transacciones.TransaccionComision', N'MontoImpuesto') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-06', '202612021000_e706_transaccion_solicitud',
        CASE WHEN COL_LENGTH(N'Transacciones.Transaccion', N'IdSolicitud') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-08', '202612031610_e708_reverso_ventanilla',
        CASE WHEN EXISTS (SELECT 1 FROM Caja.TipoMovimientoCaja WHERE Codigo = 'REVERSO_DEPOSITO')
              AND EXISTS (SELECT 1 FROM Caja.TipoMovimientoCaja WHERE Codigo = 'REVERSO_RETIRO') THEN 1 ELSE 0 END),
    ('E7-08', '202612031630_e708_movimiento_caja_denominacion',
        CASE WHEN OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-08', '202612031650_e708_inventario_jornada',
        CASE WHEN OBJECT_ID(N'Caja.InventarioJornada', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-08', 'Indice UX_Transaccion_UnReverso',
        CASE WHEN EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_Transaccion_UnReverso'
                          AND object_id = OBJECT_ID(N'Transacciones.Transaccion')) THEN 1 ELSE 0 END),
    ('E7-09', '202612031220_e709_devolucion_parcial',
        CASE WHEN COL_LENGTH(N'Caja.CuadreCaja', N'BorradorConteo') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-10', '202612111000_e710_aporte_ventanilla (disparador del cuadre)',
        CASE WHEN OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales')) LIKE N'%Aporte_Certificado%'
             THEN 1 ELSE 0 END),
    ('E6-09', '202612081200_e609_aportes',
        CASE WHEN OBJECT_ID(N'Cuentas.RedencionAportes', N'U') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7', '202612021300_e7_parametros_caja',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO') THEN 1 ELSE 0 END),
    ('E7-02', '202612081700_e702_horario_caja',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_HORARIO_LUNES') THEN 1 ELSE 0 END),
    ('E7-08', '202612081600_e708_diferencia_sin_autorizar',
        CASE WHEN OBJECT_ID(N'Caja.trg_JornadasCaja_DiferenciaAutorizada', N'TR') IS NOT NULL THEN 1 ELSE 0 END),
    ('E7-11', '202612031640_e711_cupo_recepcion',
        CASE WHEN OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion', N'P'))
                  LIKE N'%Transferencia_Recibida%' THEN 1 ELSE 0 END),
    ('CAJ-10', '202612091800_caj10_series_parametrizadas',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_SERIES_DENOMINACIONES') THEN 1 ELSE 0 END),
    ('CAJ', '202612101000_caj_monto_minimo_apertura',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'CAJ_MONTO_MINIMO_APERTURA') THEN 1 ELSE 0 END),
    ('E7-10', '202612111000_e710_aporte_ventanilla (banderas)',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_APORTE') THEN 1 ELSE 0 END),
    ('E0-08', '202612121000_e008_maximo_intentos_recuperacion',
        CASE WHEN EXISTS (SELECT 1 FROM Parametros.Parametro WHERE Clave = 'APR_MAX_INTENTOS_RECUPERACION') THEN 1 ELSE 0 END)
) AS m (Historia, Migracion, Presente)
ORDER BY Historia, Migracion;

/* 2 · Banderas de función: valores cargados (la vigente es la de mayor VigenciaDesde <= hoy). */
SELECT p.Clave, v.Valor, v.VigenciaDesde
FROM Parametros.Parametro AS p
LEFT JOIN Parametros.ParametroValor AS v ON v.IdParametro = p.IdParametro
WHERE p.Clave IN (
    'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO', 'FUNCION_CAJA_HORARIO',
    'FUNCION_COMISION_IMPUESTO', 'FUNCION_TRANSACCION_REVERSO',
    'FUNCION_CAJA_APORTE', 'FUNCION_CAJA_PAGO_REDENCION')
   -- E7-11 no tiene bandera: la habilita Permitido en el resultado 3.
ORDER BY p.Clave, v.VigenciaDesde;

/* 3 · Catálogo de ventanilla: qué tipos están permitidos en VENT y con qué asiento. */
SELECT t.CodigoTipo, t.Permitido, t.CodigoProcesamiento, t.CodigoTipoAsiento,
       t.CodigoMovimientoCaja, t.PrefijoComprobante, c.RequiereJornadaCaja
FROM Transacciones.TipoTransaccionCanal AS t
JOIN Canal.Canal AS c ON c.IdCanal = t.IdCanal
WHERE c.CodigoCanal = 'VENT'
ORDER BY t.CodigoTipo;

/* 4 · Configuración contable que exigen las historias pendientes de aprobación.
   El retiro se busca por su familia RET_EFECTIVO_CAJA (contabilidad_ventanilla.py);
   CAJA_RETIRO es el tipo de asiento del catálogo VENT, no el código de la plantilla.
   Los códigos TRF_* y CUENTAS_RETENCION_PAGO son los propuestos en las historias
   E7-14 a E7-16 (aún sin implementar): su 'Falta' es el estado esperado. */
SELECT 'Plantilla' AS Tipo, x.Codigo,
       CASE WHEN EXISTS (
           SELECT 1 FROM Contabilidad.PlantillaAsiento AS pa
           WHERE pa.CodigoPlantilla = x.Codigo AND pa.Estado = 1
             AND pa.VigenciaDesde <= CAST(SYSDATETIME() AS date)
             AND (pa.VigenciaHasta IS NULL OR pa.VigenciaHasta > CAST(SYSDATETIME() AS date))
       ) THEN 'Vigente' ELSE 'Falta' END AS Estado
FROM (VALUES ('CAJA_DEPOSITO'), ('RET_EFECTIVO_CAJA'), ('APORTE_CERTIFICADO'), ('APORTE_REDENCION_CAJA'),
             ('TRF_INTERBANCARIA_ENVIADA'), ('TRF_INTERBANCARIA_RECIBIDA'), ('CUENTAS_RETENCION_PAGO'))
     AS x (Codigo)
UNION ALL
SELECT 'Cuenta hoja', x.Codigo,
       CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables AS cc
                         WHERE cc.CodigoCuenta = x.Codigo AND cc.EsImputable = 1)
            THEN 'Imputable' ELSE 'Falta o no imputable' END
FROM (VALUES ('3103'), ('11010510'), ('23020505'), ('11030505'), ('11050505'), ('19902505'), ('299005'))
     AS x (Codigo)
UNION ALL
SELECT 'Regla de bóveda (ARQUEO)', CONCAT(pb.IdAgencia, ' ', pb.TipoMovimiento, ' ', pb.Naturaleza), 'Configurada'
FROM Contabilidad.PlantillaBoveda AS pb
WHERE pb.TipoMovimiento IN ('AjusteFaltante', 'AjusteSobrante')
ORDER BY Tipo, Codigo;

/* 5 · Tipos de movimiento de caja que usan depósito, retiro, aporte, pago de redención y
   reversos (el aporte usa DEPOSITO/REVERSO_DEPOSITO y el pago de redención, RETIRO). */
SELECT x.Codigo,
       CASE WHEN t.Codigo IS NULL THEN 'Falta' ELSE CONCAT(t.Naturaleza, ' · ', t.Estado) END AS Estado
FROM (VALUES ('DEPOSITO'), ('RETIRO'), ('REVERSO_DEPOSITO'), ('REVERSO_RETIRO')) AS x (Codigo)
LEFT JOIN Caja.TipoMovimientoCaja AS t ON t.Codigo = x.Codigo
ORDER BY x.Codigo;

/* 6 · Parámetros de E7 y E0-08 con su valor vigente hoy (institucional; las agencias se
   listan aparte en la columna IdAgencia). Sin valor vigente = el backend usa su
   comportamiento por defecto o rechaza la operación, según la historia. */
SELECT p.Modulo, p.Clave, p.Estado AS EstadoClave, v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta
FROM Parametros.Parametro AS p
LEFT JOIN Parametros.ParametroValor AS v
       ON v.IdParametro = p.IdParametro AND v.Estado = 'A'
      AND v.VigenciaDesde <= CAST(SYSDATETIME() AS date)
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= CAST(SYSDATETIME() AS date))
WHERE p.Clave LIKE 'CAJ[_]%' OR p.Clave LIKE 'FUNCION[_]CAJA[_]%'
   OR p.Clave IN ('FUNCION_COMISION_IMPUESTO', 'FUNCION_TRANSACCION_REVERSO',
                  'TRX_IMPUESTO_COMISION_PORCENTAJE', 'CTA_APORTE_TOPE_PORCENTAJE',
                  'CTA_REDENCION_TOPE_ACTIVO', 'CTA_REDENCION_TOPE_ANUAL_PORCENTAJE',
                  'CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS',
                  'APR_DIAS_RESALTAR', 'APR_MAX_INTENTOS_RECUPERACION')
ORDER BY p.Modulo, p.Clave, v.IdAgencia;

/* 7 · Límites de operación vigentes del canal VENT (E1-11): montos que exigen aprobación
   (E7-06) y máximos por operación y diarios. */
SELECT l.CodigoTipoTransaccion, l.GrupoID, l.IdAgencia, l.MontoRequiereAprobacion,
       l.MontoMaximoOperacion, l.MontoMaximoDiario, l.VigenciaDesde, l.VigenciaHasta, l.Estado
FROM Parametros.LimiteOperacion AS l
JOIN Canal.Canal AS c ON c.IdCanal = l.IdCanal
WHERE c.CodigoCanal = 'VENT'
  AND l.VigenciaDesde <= CAST(SYSDATETIME() AS date)
  AND (l.VigenciaHasta IS NULL OR l.VigenciaHasta >= CAST(SYSDATETIME() AS date))
ORDER BY l.CodigoTipoTransaccion, l.GrupoID, l.IdAgencia;

/* 8 · Liquidaciones de aportes aprobadas: con una fila aquí el reverso del aporte se
   rechaza (E7-10). Pendiente = aprobada y sin pago total. */
SELECT CASE WHEN r.MontoPagado < r.MontoNeto THEN 'Pendiente de pago' ELSE 'Pagada' END AS Situacion,
       COUNT(*) AS Liquidaciones, SUM(r.MontoAportes) AS MontoAportes, SUM(r.MontoPagado) AS MontoPagado
FROM Cuentas.RedencionAportes AS r
GROUP BY CASE WHEN r.MontoPagado < r.MontoNeto THEN 'Pendiente de pago' ELSE 'Pagada' END;

/* 9 · Tope de reintentos de E0-08 (sin valor vigente el backend usa 10). Usar este valor
   como @tope en el script de SeguridadDB. */
SELECT COALESCE(MAX(v.Valor), '10 (predeterminado del backend)') AS AprMaxIntentosRecuperacion
FROM Parametros.Parametro AS p
JOIN Parametros.ParametroValor AS v ON v.IdParametro = p.IdParametro AND v.Estado = 'A'
 AND v.VigenciaDesde <= CAST(SYSDATETIME() AS date)
 AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= CAST(SYSDATETIME() AS date))
WHERE p.Clave = 'APR_MAX_INTENTOS_RECUPERACION';

/* 10 · Comprobantes de E0-08 de los últimos 30 días en CooperativaDB. Una solicitud que en
   SeguridadDB sigue Aprobada y aparece aquí ya se aplicó: la recuperación la cierra como
   Ejecutada; nunca se resuelve como Fallida. */
SELECT a.IdOrganizacion, a.CodigoTransaccion, a.IdSolicitud, a.FechaEjecucionUTC
FROM Seguridad.AprobacionAplicada AS a
WHERE a.FechaEjecucionUTC >= DATEADD(day, -30, SYSUTCDATETIME())
ORDER BY a.FechaEjecucionUTC DESC;
