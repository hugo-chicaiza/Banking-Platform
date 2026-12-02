/* E7-01 / E7-03 / E7-04 · Verificación de esquema. SOLO LECTURA.
   Ejecutar en CooperativaDB; la última consulta va en SeguridadDB.
   No lee datos de clientes: solo catálogo del sistema y catálogos institucionales.
   Cada fila indica la migración que crea el objeto y si ya existe (1) o falta (0). */

-- CooperativaDB
SELECT v.Migracion, v.Objeto,
       CASE WHEN v.Existe IS NULL THEN 0 ELSE 1 END AS Existe
FROM (VALUES
    ('202612030900_e111_limites_operacion (E1-11, rama propia)', 'Parametros.LimiteOperacion + UX_LimiteOperacion_Alcance',
        (SELECT TOP (1) index_id FROM sys.indexes
         WHERE object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
           AND name = N'UX_LimiteOperacion_Alcance')),
    ('202612010900_e7401_reintento_ventanilla', 'Transacciones.ReintentoVentanilla',
        OBJECT_ID(N'Transacciones.ReintentoVentanilla', N'U')),
    ('202612011000_e7401_secuencia_comprobante', 'Transacciones.SecuenciaComprobante',
        OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U')),
    ('202612011200_e7401_secuencia_diaria', 'Transacciones.SecuenciaDiaria',
        OBJECT_ID(N'Transacciones.SecuenciaDiaria', N'U')),
    ('202612011300_e7401_idempotencia_operacion', 'Transaccion.ClaveIdempotencia (IdCanal, clave)',
        (SELECT TOP (1) index_id FROM sys.indexes
         WHERE object_id = OBJECT_ID(N'Transacciones.Transaccion')
           AND name = N'UX_Transaccion_IdempotenciaCanal')),
    ('202612011400_e7401_operaciones_canal', 'Transacciones.TipoTransaccionCanal',
        OBJECT_ID(N'Transacciones.TipoTransaccionCanal', N'U')),
    ('202612011450_e705_trazabilidad_comision', 'TransaccionComision.IdTransaccionCobro',
        COL_LENGTH(N'Transacciones.TransaccionComision', N'IdTransaccionCobro')),
    ('202612011500_e705_autorizacion_comision', 'usp_AutorizarOperacion.@ComisionAplicada',
        (SELECT TOP (1) parameter_id FROM sys.parameters
         WHERE object_id = OBJECT_ID(N'Transacciones.usp_AutorizarOperacion')
           AND name = N'@ComisionAplicada')),
    ('202612011600_e7401_rechazo_sin_cuenta', 'Transacciones.RechazoVentanillaSinCuenta',
        OBJECT_ID(N'Transacciones.RechazoVentanillaSinCuenta', N'U')),
    ('202612021000_e706_transaccion_solicitud', 'Transaccion.IdSolicitud',
        COL_LENGTH(N'Transacciones.Transaccion', N'IdSolicitud')),
    ('202612021100_e7401_metadatos_operacion', 'TipoTransaccionCanal.PrefijoComprobante',
        COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante')),
    ('202612021200_e703_transaccion_persona', 'Transacciones.TransaccionPersona',
        OBJECT_ID(N'Transacciones.TransaccionPersona', N'U')),
    ('202612021300_e7_parametros_caja', 'Parametro CAJ_SERIES_DENOMINACIONES',
        (SELECT TOP (1) IdParametro FROM Parametros.Parametro WHERE Clave = 'CAJ_SERIES_DENOMINACIONES')),
    ('202612021400_e7401_autorizador_capas (SP compartido)', 'usp_AutorizarOperacion capas E7-01',
        NULLIF(CHARINDEX(N'E7401_AUTORIZADOR_CAPAS',
            OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion'))), 0)),
    ('202612031000_e7401_secuencia_comprobante_varchar', 'IdAgencia varchar(3) NOT NULL + PK + CK',
        (SELECT c.column_id
         FROM sys.columns c
         JOIN sys.check_constraints ck ON ck.parent_object_id = c.object_id
         WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U')
           AND c.name = N'IdAgencia' AND TYPE_NAME(c.user_type_id) = N'varchar'
           AND c.max_length = 3 AND c.is_nullable = 0
           AND ck.name = N'CK_SecuenciaComprobante_Agencia'
           AND ck.is_disabled = 0 AND ck.is_not_trusted = 0
           AND OBJECT_ID(N'Transacciones.PK_SecuenciaComprobante', N'PK') IS NOT NULL)),
    ('PR #618 (reutilizar, no crear)', 'Contabilidad.CierreDiario',
        OBJECT_ID(N'Contabilidad.CierreDiario', N'U'))
) AS v (Migracion, Objeto, Existe)
ORDER BY v.Migracion;

-- Contrastar la intercalación con la lectura previa a la reconciliación.
SELECT c.collation_name AS IntercalacionIdAgencia
FROM sys.columns c
WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante', N'U')
  AND c.name = N'IdAgencia';

-- Columnas de versiones preliminares que NO deben existir (idempotencia duplicada o global).
SELECT c.name AS ColumnaPreliminar, TYPE_NAME(c.user_type_id) AS Tipo
FROM sys.columns c
WHERE c.object_id = OBJECT_ID(N'Transacciones.Transaccion')
  AND (c.name IN (N'HashContenido', N'ClaveIdempotenciaVentanilla')
       OR (c.name = N'ClaveIdempotencia' AND TYPE_NAME(c.user_type_id) = N'uniqueidentifier'));

-- Configuración institucional pendiente (scripts/sql/e7/configurar_azure_e7.sql).
IF COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NOT NULL
    EXEC(N'SELECT t.CodigoTipo, c.CodigoCanal, t.CodigoProcesamiento, t.CodigoTipoAsiento,
                  t.PrefijoComprobante
           FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal = t.IdCanal;');

-- Canales por código (los Id difieren entre ambientes: nunca fijarlos en código).
SELECT IdCanal, CodigoCanal, Estado FROM Canal.Canal ORDER BY IdCanal;

-- Parámetros institucionales que habilitan o condicionan la ventanilla.
SELECT p.Clave, p.Estado,
       (SELECT COUNT(*) FROM Parametros.ParametroValor v
        WHERE v.IdParametro = p.IdParametro AND v.Estado = 'A') AS ValoresActivos
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO', 'CAJ_MONTO_ORIGEN_FONDOS',
                  'CAJ_SERIES_DENOMINACIONES');

/* SeguridadDB (ejecutar por separado):
SELECT v.Migracion, v.Codigo, CASE WHEN v.Existe IS NULL THEN 0 ELSE 1 END AS Existe
FROM (VALUES
    ('202612011100_e7401_evento_rechazo', 'TRX_RECHAZADA',
        (SELECT TOP (1) 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'TRX_RECHAZADA')),
    ('202612030900_e111_limite_evento (E1-11, rama propia)', 'PAR_LIMITE_REGISTRADO',
        (SELECT TOP (1) 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'PAR_LIMITE_REGISTRADO')),
    ('202612021010_e7401_evento_operacion', 'TRX_OPERACION',
        (SELECT TOP (1) 1 FROM Auditoria.TipoEvento WHERE CodigoEvento = 'TRX_OPERACION')),
    ('202612021005_e706_aprobacion_monetaria', 'CAJA-MONETARIA',
        (SELECT TOP (1) 1 FROM Seguridad.TransaccionesInterfaz
         WHERE CodigoTransaccion = 'CAJA-MONETARIA'))
) AS v (Migracion, Codigo, Existe);
*/
