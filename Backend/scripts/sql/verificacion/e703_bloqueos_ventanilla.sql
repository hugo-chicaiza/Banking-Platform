/* E7-03 · Verificación de los bloqueos del depósito en ventanilla. SOLO LECTURA.

   Ejecutar en CooperativaDB con SSMS, antes y después de 202612091800 y de
   configurar_azure_e703_deposito.sql. Solo SELECT: no crea tablas temporales, no fija
   contexto ni cambia datos. No lee datos de clientes: catálogos, parámetros, definiciones
   del sistema y conteos agregados.

   Resultados:
    1. Base y objetos previos (migraciones E7, E7-08 y CAJ-10).
    2. Boveda.usp_RegistrarSeriesBilletes: versión reconocida por su huella y valores fijos.
    3. Estructura real: columnas, restricciones e índices de las tablas involucradas.
    4. Definición de los parámetros de caja.
    5. Valores de los parámetros con su vigencia y el valor vigente hoy por alcance.
    6. Inconsistencias de alcance: valores por agencia en parámetros solo globales.
    7. CAJ_SERIES_DENOMINACIONES contra Catalogo.Denominacion.
    8. Catálogo de denominaciones.
    9. Ventanillas: límite de efectivo por caja física.
   10. Dependencias del depósito y del retiro: VENT, código de procesamiento, país de cada
       agencia (Agencia → Ciudad → País), comisiones y cobro por SIS. Es la comprobación
       de lo que el backend resuelve del catálogo tras configurar_azure_e703_deposito.sql
       y configurar_azure_e704_retiro.sql.
   11. Series ya registradas (conteos) y depósitos de crédito que podrían verse afectados.
   12. Definición completa del procedimiento (guardarla antes de aplicar 202612091800). */

SET NOCOUNT ON;
DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');

-- 1. Base y objetos previos ------------------------------------------------------------
SELECT DB_NAME() AS Base, @Hoy AS FechaEcuador, @@VERSION AS Servidor;

SELECT v.Requisito, v.Objeto, CASE WHEN v.Existe IS NULL THEN 0 ELSE 1 END AS Existe
FROM (VALUES
    ('202612021200_e703_transaccion_persona', 'Transacciones.TransaccionPersona',
        OBJECT_ID(N'Transacciones.TransaccionPersona', N'U')),
    ('202612021200_e703_transaccion_persona', 'Parametro CAJ_MONTO_ORIGEN_FONDOS',
        (SELECT TOP (1) IdParametro FROM Parametros.Parametro WHERE Clave = 'CAJ_MONTO_ORIGEN_FONDOS')),
    ('202612021300_e7_parametros_caja', 'Parametro CAJ_SERIES_DENOMINACIONES',
        (SELECT TOP (1) IdParametro FROM Parametros.Parametro WHERE Clave = 'CAJ_SERIES_DENOMINACIONES')),
    ('202612021300_e7_parametros_caja', 'Parametro FUNCION_CAJA_DEPOSITO',
        (SELECT TOP (1) IdParametro FROM Parametros.Parametro WHERE Clave = 'FUNCION_CAJA_DEPOSITO')),
    ('202612021100_e7401_metadatos_operacion', 'TipoTransaccionCanal.PrefijoComprobante',
        COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante')),
    ('202612011300_e7401_idempotencia_operacion', 'Transaccion.ClaveIdempotencia',
        COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia')),
    ('202612031630_e708_movimiento_caja_denominacion', 'Caja.MovimientoCajaDenominacion',
        OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U')),
    ('Base (CAJ-10)', 'Boveda.BilleteSerie', OBJECT_ID(N'Boveda.BilleteSerie', N'U')),
    ('Base (CAJ-10)', 'Boveda.usp_RegistrarSeriesBilletes',
        OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes', N'P')),
    ('Base (CAJ-01)', 'Caja.CajaFisica.LimiteEfectivoCaja',
        COL_LENGTH(N'Caja.CajaFisica', N'LimiteEfectivoCaja')),
    ('E0-01 (si está activo)', 'Migracion.Bitacora', OBJECT_ID(N'Migracion.Bitacora', N'U'))
) AS v (Requisito, Objeto, Existe);

-- 2. Versión del procedimiento de series -----------------------------------------------
SELECT
    CASE WHEN CHARINDEX(N'CAJ10_SERIES_PARAMETRIZADAS', d.Definicion) > 0 THEN 1 ELSE 0 END
        AS Version202612091800,
    CASE WHEN CHARINDEX(N'NOT IN (50.00, 100.00)', d.Definicion) > 0 THEN 1 ELSE 0 END
        AS TieneValoresFijos50y100,
    CASE WHEN CHARINDEX(N'CAJ_SERIES_DENOMINACIONES', d.Definicion) > 0 THEN 1 ELSE 0 END
        AS LeeElParametro,
    LEN(d.Definicion) AS Longitud,
    h.Sha256SinCR,
    CASE h.Sha256SinCR
        WHEN '8002F5A23DE3C830766E4AF2CF094B4DAE3E285F9A6DBB40664BA745A9D5D624' THEN 'ORIGINAL AZURE (50 y 100 fijos)'
        WHEN '3FD641B5B6DD215DA2FBC71435B1F3E20686518E37AEC81B630D263788D351C9' THEN 'ORIGINAL LABORATORIO (50 y 100 fijos)'
        WHEN 'F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C' THEN '202612091800'
        WHEN '81F3BA72A43E06F3633BA9D350D5868B80F97F292F03B541AC6647380A7DD4C5' THEN '202612141900 (depósito y aporte)'
        WHEN '401CFD69A16302595B035BF7943B6E2FE9B8B1201D97451EC541AB7D18C320CA' THEN '202612091800 (importada por BACPAC)'
        WHEN '20E0E36E9787151F3C3868AC0F252A8CB46063940C6A872C3BDE8AEE556B645D' THEN '202612141900 (depósito y aporte; importada por BACPAC)'
        ELSE 'DESCONOCIDA: 202612091800 no la reemplaza' END AS VersionReconocida,
    (SELECT CONVERT(char(64), e.value) FROM sys.extended_properties e
     WHERE e.class = 1 AND e.minor_id = 0 AND e.name = N'CAJ10_DefinicionAnterior'
       AND e.major_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')) AS DefinicionAnterior,
    o.modify_date AS UltimaModificacion
FROM (SELECT OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')) AS Definicion) d
-- Huella del texto sin CR, tal como lo guarda SQL Server: no depende de cómo SSMS guarde los saltos.
CROSS APPLY (SELECT CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
                 REPLACE(d.Definicion, NCHAR(13), N''))), 2) AS Sha256SinCR) h
CROSS JOIN (SELECT modify_date FROM sys.objects
            WHERE object_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')) o;

SELECT p.parameter_id, p.name, TYPE_NAME(p.user_type_id) AS Tipo, p.max_length
FROM sys.parameters p
WHERE p.object_id = OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')
ORDER BY p.parameter_id;

-- 3. Estructura real -------------------------------------------------------------------
SELECT OBJECT_SCHEMA_NAME(c.object_id) + '.' + OBJECT_NAME(c.object_id) AS Tabla,
       c.column_id, c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo,
       c.max_length, c.precision, c.scale, c.is_nullable, c.collation_name
FROM sys.columns c
WHERE c.object_id IN (OBJECT_ID(N'Boveda.BilleteSerie'), OBJECT_ID(N'Catalogo.Denominacion'),
                      OBJECT_ID(N'Caja.CajaFisica'), OBJECT_ID(N'Parametros.Parametro'),
                      OBJECT_ID(N'Parametros.ParametroValor'),
                      OBJECT_ID(N'Caja.MovimientoCajaDenominacion'))
ORDER BY Tabla, c.column_id;

SELECT OBJECT_SCHEMA_NAME(k.parent_object_id) + '.' + OBJECT_NAME(k.parent_object_id) AS Tabla,
       k.name AS Restriccion, k.type_desc AS Tipo, k.is_disabled, k.is_not_trusted,
       k.definicion AS Definicion
FROM (
    SELECT parent_object_id, name, type_desc, is_disabled, is_not_trusted, definition AS definicion
    FROM sys.check_constraints
    UNION ALL
    SELECT d.parent_object_id, d.name, d.type_desc, 0, 0, d.definition
    FROM sys.default_constraints d
    UNION ALL
    SELECT f.parent_object_id, f.name, f.type_desc, f.is_disabled, f.is_not_trusted,
           OBJECT_SCHEMA_NAME(f.referenced_object_id) + '.' + OBJECT_NAME(f.referenced_object_id)
    FROM sys.foreign_keys f
) k
WHERE k.parent_object_id IN (OBJECT_ID(N'Boveda.BilleteSerie'), OBJECT_ID(N'Catalogo.Denominacion'),
                             OBJECT_ID(N'Caja.CajaFisica'), OBJECT_ID(N'Parametros.ParametroValor'),
                             OBJECT_ID(N'Caja.MovimientoCajaDenominacion'))
ORDER BY Tabla, k.type_desc, k.name;

SELECT OBJECT_SCHEMA_NAME(i.object_id) + '.' + OBJECT_NAME(i.object_id) AS Tabla,
       i.name AS Indice, i.type_desc, i.is_unique, i.is_primary_key, i.has_filter,
       i.filter_definition,
       STUFF((SELECT ', ' + c.name + CASE WHEN ic.is_descending_key = 1 THEN ' DESC' ELSE '' END
              FROM sys.index_columns ic JOIN sys.columns c
                ON c.object_id = ic.object_id AND c.column_id = ic.column_id
              WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
              ORDER BY ic.key_ordinal FOR XML PATH('')), 1, 2, '') AS Columnas
FROM sys.indexes i
WHERE i.object_id IN (OBJECT_ID(N'Boveda.BilleteSerie'), OBJECT_ID(N'Catalogo.Denominacion'),
                      OBJECT_ID(N'Caja.CajaFisica'), OBJECT_ID(N'Parametros.ParametroValor'))
  AND i.type > 0
ORDER BY Tabla, i.index_id;

SELECT OBJECT_SCHEMA_NAME(t.parent_id) + '.' + OBJECT_NAME(t.parent_id) AS Tabla,
       t.name AS Disparador, t.is_disabled
FROM sys.triggers t
WHERE t.parent_id IN (OBJECT_ID(N'Boveda.BilleteSerie'), OBJECT_ID(N'Parametros.ParametroValor'),
                      OBJECT_ID(N'Caja.CajaFisica'), OBJECT_ID(N'Catalogo.Denominacion'));

-- 4. Definición de los parámetros ------------------------------------------------------
SELECT p.IdParametro, p.Clave, p.Modulo, p.TipoDato, p.Unidad, p.ValorMinimo, p.ValorMaximo,
       p.ValoresPermitidos, p.EsSensible, p.AdmiteAgencia, p.Estado
FROM Parametros.Parametro p
WHERE p.Clave IN ('CAJ_MONTO_ORIGEN_FONDOS', 'CAJ_SERIES_DENOMINACIONES',
                  'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO')
   OR p.Clave LIKE 'CAJ[_]%'
ORDER BY p.Clave;

-- 5. Valores con vigencia y el vigente hoy por alcance ---------------------------------
SELECT p.Clave, v.IdParametroValor, ISNULL(v.IdAgencia, '(global)') AS Alcance, v.Valor,
       v.VigenciaDesde, v.VigenciaHasta, v.Estado, v.CreadoPor, v.IdSolicitud,
       v.IdValorAnterior, v.FechaCreacion,
       CASE WHEN v.Estado = 'A' AND v.VigenciaDesde <= @Hoy
             AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy) THEN 1 ELSE 0 END AS VigenteHoy
FROM Parametros.Parametro p
JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro
WHERE p.Clave IN ('CAJ_MONTO_ORIGEN_FONDOS', 'CAJ_SERIES_DENOMINACIONES',
                  'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO')
ORDER BY p.Clave, Alcance, v.VigenciaDesde;

-- Sin fila en esta consulta = el parámetro no tiene valor vigente hoy en ese alcance.
SELECT p.Clave, p.AdmiteAgencia,
       (SELECT TOP (1) v.Valor FROM Parametros.ParametroValor v
        WHERE v.IdParametro = p.IdParametro AND v.IdAgencia IS NULL AND v.Estado = 'A'
          AND v.VigenciaDesde <= @Hoy AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy)
        ORDER BY v.VigenciaDesde DESC) AS ValorGlobalHoy,
       (SELECT COUNT(*) FROM Parametros.ParametroValor v
        WHERE v.IdParametro = p.IdParametro AND v.IdAgencia IS NOT NULL AND v.Estado = 'A'
          AND v.VigenciaDesde <= @Hoy AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy))
           AS AgenciasConValorHoy
FROM Parametros.Parametro p
WHERE p.Clave IN ('CAJ_MONTO_ORIGEN_FONDOS', 'CAJ_SERIES_DENOMINACIONES',
                  'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO')
ORDER BY p.Clave;

-- 6. Valores por agencia en parámetros que solo admiten alcance global ------------------
-- Debe quedar vacío. El script anterior aplicaba @Agencia a todos los valores, incluido
-- CAJ_MONTO_ORIGEN_FONDOS, sin pasar por la validación de E0-09.
SELECT p.Clave, v.IdParametroValor, v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta,
       v.CreadoPor
FROM Parametros.Parametro p
JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro
WHERE p.AdmiteAgencia = 0 AND v.IdAgencia IS NOT NULL AND v.Estado = 'A'
ORDER BY p.Clave, v.IdAgencia;

-- 7. CAJ_SERIES_DENOMINACIONES contra el catálogo --------------------------------------
-- Cada elemento de cada valor activo: debe ser un billete activo (EsBilleteActivo = 1).
SELECT v.IdParametroValor, ISNULL(v.IdAgencia, '(global)') AS Alcance, v.VigenciaDesde,
       v.VigenciaHasta, ISJSON(v.Valor) AS EsJson, e.[key] AS Posicion, e.value AS Elemento,
       e.type AS TipoJson, TRY_CONVERT(decimal(10,2), e.value) AS ValorFacial,
       d.IdDenominacion, d.TipoPieza, d.Estado AS EstadoDenominacion,
       CASE WHEN d.TipoPieza = 'Billete' AND d.Estado = 'A' THEN 1 ELSE 0 END AS EsBilleteActivo
FROM Parametros.Parametro p
JOIN Parametros.ParametroValor v ON v.IdParametro = p.IdParametro AND v.Estado = 'A'
OUTER APPLY (SELECT [key], value, type FROM OPENJSON(CASE WHEN ISJSON(v.Valor) = 1
                                                         THEN v.Valor END)) e
LEFT JOIN Catalogo.Denominacion d
  ON d.TipoPieza = 'Billete' AND d.Valor = TRY_CONVERT(decimal(10,2), e.value)
WHERE p.Clave = 'CAJ_SERIES_DENOMINACIONES'
ORDER BY v.VigenciaDesde, Alcance, e.[key];

-- 8. Catálogo de denominaciones --------------------------------------------------------
SELECT IdDenominacion, TipoPieza, Valor, Descripcion, Estado
FROM Catalogo.Denominacion
ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC;

-- 9. Ventanillas y su límite de efectivo -----------------------------------------------
-- LimiteEfectivoCaja NULL = la ventanilla no controla el exceso de efectivo (E7-03 AC3).
SELECT c.IdAgencia, a.Codigo AS CodigoAgencia, a.Estado AS EstadoAgencia, c.IdCajaFisica,
       c.CodigoCaja, c.Estado AS Activa, c.DescripcionEstado, c.LimiteEfectivoCaja,
       (SELECT COUNT(*) FROM Caja.JornadasCaja j
        WHERE j.IdCajaFisica = c.IdCajaFisica AND j.Estado = 'ABIERTA') AS JornadasAbiertas
FROM Caja.CajaFisica c
LEFT JOIN Organizacion.Agencia a ON a.IdAgencia = c.IdAgencia
ORDER BY c.IdAgencia, c.CodigoCaja;

SELECT c.IdAgencia, COUNT(*) AS Ventanillas,
       SUM(CASE WHEN c.Estado = 1 THEN 1 ELSE 0 END) AS Activas,
       SUM(CASE WHEN c.Estado = 1 AND c.LimiteEfectivoCaja IS NULL THEN 1 ELSE 0 END)
           AS ActivasSinLimite,
       MIN(c.LimiteEfectivoCaja) AS LimiteMinimo, MAX(c.LimiteEfectivoCaja) AS LimiteMaximo
FROM Caja.CajaFisica c
GROUP BY c.IdAgencia
ORDER BY c.IdAgencia;

-- 10. Dependencias del depósito y del retiro -------------------------------------------
SELECT c.CodigoCanal, c.IdCanal, c.Estado AS EstadoCanal, t.CodigoTipo, t.Permitido,
       t.CodigoProcesamiento, t.CodigoTipoAsiento, t.CodigoMovimientoCaja, t.PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal t
JOIN Canal.Canal c ON c.IdCanal = t.IdCanal
WHERE (c.CodigoCanal = 'VENT' AND t.CodigoTipo IN ('Deposito', 'Retiro'))
   OR (c.CodigoCanal = 'SIS' AND t.CodigoTipo = 'Cobro_Comision')
ORDER BY c.CodigoCanal, t.CodigoTipo;

-- Lo que el backend resuelve del catálogo (sin variables del App Service): canal VENT
-- activo y fila permitida por tipo con el movimiento de caja esperado.
SELECT e.CodigoTipo, c.IdCanal, c.Estado AS EstadoCanal, t.Permitido, t.CodigoProcesamiento,
       t.CodigoMovimientoCaja, t.CodigoTipoAsiento, t.PrefijoComprobante,
       CASE WHEN c.Estado = 'A' AND t.Permitido = 1 AND t.CodigoMovimientoCaja = e.Movimiento
             AND LEN(t.CodigoProcesamiento) = 6 THEN 'LISTO' ELSE 'REVISAR' END AS Resultado
FROM (VALUES ('Deposito', 'DEPOSITO'), ('Retiro', 'RETIRO')) e (CodigoTipo, Movimiento)
LEFT JOIN Canal.Canal c ON c.CodigoCanal = 'VENT'
LEFT JOIN Transacciones.TipoTransaccionCanal t ON t.IdCanal = c.IdCanal AND t.CodigoTipo = e.CodigoTipo
ORDER BY e.CodigoTipo;

-- País de cada agencia activa (Agencia → Ciudad → País).
SELECT a.IdAgencia, ci.Nombre AS Ciudad, p.CodigoPais, p.Estado AS EstadoPais,
       CASE WHEN p.Estado = 'A' THEN 'LISTO' ELSE 'REVISAR' END AS Resultado
FROM Organizacion.Agencia a
LEFT JOIN Catalogo.Ciudad ci ON ci.IdCiudad = a.IdCiudad
LEFT JOIN Catalogo.Paises p ON p.CodigoPais = ci.CodigoPais
WHERE a.Estado = 'A'
ORDER BY a.IdAgencia;

-- Comisiones vigentes hoy para el depósito y el retiro en VENT. Si hay alguna para el
-- depósito, el cobro por SIS (configurar_azure_e705_cobro_sis.sql) es requisito.
SELECT a.CodigoTipoTransaccion, k.IdComision, k.CodigoComision, k.TipoCalculo, v.Valor,
       k.MontoMinimo, k.MontoMaximo, v.VigenciaDesde, v.VigenciaHasta
FROM Transacciones.Comisiones k
JOIN Canal.Canal c ON c.IdCanal = k.IdCanal AND c.CodigoCanal = 'VENT'
JOIN Transacciones.ComisionValor v ON v.IdComision = k.IdComision
JOIN Transacciones.ComisionTipoTransaccion a
  ON a.IdComision = k.IdComision AND a.IdCanal = k.IdCanal AND a.Estado = 'A'
 AND a.CodigoTipoTransaccion IN ('Deposito', 'Retiro')
 AND a.VigenciaDesde <= @Hoy AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta > @Hoy)
WHERE k.Estado = 'A' AND v.VigenciaDesde <= @Hoy
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > @Hoy)
ORDER BY a.CodigoTipoTransaccion, k.IdComision;

-- 11. Series registradas y posible impacto en E9-09 -------------------------------------
SELECT d.TipoPieza, d.Valor, b.Estado, COUNT(*) AS Series, COUNT(DISTINCT b.IdTransaccion) AS Depositos
FROM Boveda.BilleteSerie b
JOIN Catalogo.Denominacion d ON d.IdDenominacion = b.IdDenominacion
GROUP BY d.TipoPieza, d.Valor, b.Estado
ORDER BY d.Valor DESC;

-- Depósitos en VENT de los últimos 30 días por denominación (solo conteos): orienta cuántas
-- operaciones exigirían series y cuántos cobros de E9-09 se rechazarían con cada lista.
-- Requiere 202612031630 (E7-08); sin ella esta consulta no se ejecuta.
IF OBJECT_ID(N'Caja.MovimientoCajaDenominacion', N'U') IS NOT NULL
SELECT d.TipoPieza, d.Valor, COUNT(DISTINCT m.IdTransaccion) AS Depositos, SUM(p.Cantidad) AS Piezas
FROM Caja.MovimientosCaja m
JOIN Transacciones.Transaccion t ON t.IdTransaccion = m.IdTransaccion
JOIN Caja.MovimientoCajaDenominacion p ON p.IdMovimientoCaja = m.IdMovimientoCaja
JOIN Catalogo.Denominacion d ON d.IdDenominacion = p.IdDenominacion
WHERE t.TipoTransaccion = 'Deposito' AND t.FechaHoraSistema >= DATEADD(day, -30, @Hoy)
GROUP BY d.TipoPieza, d.Valor
ORDER BY d.Valor DESC;

-- 12. Definición completa (guardar el resultado antes de aplicar 202612091800) ----------
SELECT OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')) AS DefinicionActual;
