/* E7 · Matriz de habilitación: estado del ambiente (solo lectura).
   Ejecutar en SSMS sobre CooperativaDB del servidor a verificar (p. ej. enquohub1).
   Solo SELECT: no crea, modifica ni borra nada. Guardar los cuatro resultados como evidencia
   en docs/E7-matriz-habilitacion.md. */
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
        CASE WHEN OBJECT_ID(N'Cuentas.RedencionAportes', N'U') IS NOT NULL THEN 1 ELSE 0 END)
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

/* 4 · Configuración contable que exigen las historias pendientes de aprobación. */
SELECT 'Plantilla' AS Tipo, x.Codigo,
       CASE WHEN EXISTS (
           SELECT 1 FROM Contabilidad.PlantillaAsiento AS pa
           WHERE pa.CodigoPlantilla = x.Codigo AND pa.Estado = 1
             AND pa.VigenciaDesde <= CAST(SYSDATETIME() AS date)
             AND (pa.VigenciaHasta IS NULL OR pa.VigenciaHasta > CAST(SYSDATETIME() AS date))
       ) THEN 'Vigente' ELSE 'Falta' END AS Estado
FROM (VALUES ('CAJA_DEPOSITO'), ('CAJA_RETIRO'), ('APORTE_CERTIFICADO'), ('APORTE_REDENCION_CAJA'),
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
