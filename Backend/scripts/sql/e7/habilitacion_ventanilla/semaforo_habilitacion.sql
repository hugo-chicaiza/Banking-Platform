/* E7-03 / E7-04 · Semáforo de habilitación del depósito y el retiro en ventanilla.
   SOLO LECTURA. Para después del PR #700: el backend ya no lee variables del App Service,
   todo sale del catálogo y de E0-09.

   Ejecutar en CooperativaDB con SSMS antes de configurar y otra vez después. Una fila por
   requisito: LISTO, REVISAR (bloquea), DECISION (falta una decisión institucional) o INFO.
   No modifica datos: solo usa una variable de tabla. El detalle de cada punto está en
   verificacion/e703_bloqueos_ventanilla.sql; el orden de trabajo, en LEEME.md. */
SET NOCOUNT ON;
DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
DECLARE @r TABLE (Orden int, Operacion varchar(10), Requisito nvarchar(120),
                  Estado varchar(10), Detalle nvarchar(400));
-- Plantilla: la que usa el backend al contabilizar (contabilidad_ventanilla.py): el
-- depósito, CAJA_DEPOSITO; el retiro, la familia RET_EFECTIVO_CAJA. No es el
-- CodigoTipoAsiento de la fila VENT (en el retiro, CAJA_RETIRO es el tipo de asiento).
DECLARE @Ops TABLE (Tipo varchar(10), Movimiento varchar(20), Bandera varchar(60),
                    Plantilla varchar(50));
INSERT @Ops VALUES ('Deposito', 'DEPOSITO', 'FUNCION_CAJA_DEPOSITO', 'CAJA_DEPOSITO'),
                   ('Retiro', 'RETIRO', 'FUNCION_CAJA_RETIRO', 'RET_EFECTIVO_CAJA');

-- Valor vigente hoy de un parámetro, institucional o por agencia.
DECLARE @Vigentes TABLE (Clave varchar(60), IdAgencia char(3) NULL, Valor nvarchar(500));
INSERT @Vigentes
SELECT p.Clave, v.IdAgencia, v.Valor
FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro AND p.Estado = 'A'
WHERE v.Estado = 'A' AND v.VigenciaDesde <= @Hoy
  AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Hoy)
  AND p.Clave IN ('CAJ_MONTO_ORIGEN_FONDOS', 'CAJ_SERIES_DENOMINACIONES',
                  'FUNCION_CAJA_DEPOSITO', 'FUNCION_CAJA_RETIRO');

-- 1. Objetos de las migraciones E7 que usa la ventanilla.
INSERT @r
SELECT 1, 'Ambas', N'Migraciones E7 aplicadas',
       CASE WHEN f.Faltan = 0 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(f.Faltan, N' objeto(s) faltante(s); ver verificacion/e7_esquema_ventanilla.sql')
FROM (SELECT
        CASE WHEN OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NULL THEN 1 ELSE 0 END
      + CASE WHEN OBJECT_ID(N'Transacciones.SecuenciaDiaria', N'U') IS NULL THEN 1 ELSE 0 END
      + CASE WHEN COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NULL THEN 1 ELSE 0 END
      + CASE WHEN COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'CodigoMovimientoCaja') IS NULL THEN 1 ELSE 0 END
      + CASE WHEN COL_LENGTH(N'Transacciones.Transaccion', N'ClaveIdempotencia') IS NULL THEN 1 ELSE 0 END
      AS Faltan) f;

-- 2. Canal VENT: un único canal activo con ese código.
INSERT @r
SELECT 2, 'Ambas', N'Canal VENT activo y único',
       CASE WHEN COUNT(*) = 1 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(COUNT(*), N' canal(es) VENT activo(s)')
FROM Canal.Canal WHERE CodigoCanal = 'VENT' AND Estado = 'A';

-- 3. Fila de la operación en VENT y su plantilla contable vigente.
INSERT @r
SELECT 3, o.Tipo, N'Operación permitida en VENT con procesamiento, movimiento y prefijo',
       CASE WHEN t.Permitido = 1 AND t.CodigoMovimientoCaja = o.Movimiento
                 AND LEN(t.CodigoProcesamiento) = 6
                 AND t.CodigoProcesamiento COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9]%'
                 AND LEN(t.PrefijoComprobante) = 3 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(N'Procesamiento ', COALESCE(t.CodigoProcesamiento, N'—'), N', movimiento ',
              COALESCE(t.CodigoMovimientoCaja, N'—'), N', prefijo ',
              COALESCE(t.PrefijoComprobante, N'—'))
FROM @Ops o
LEFT JOIN Canal.Canal c ON c.CodigoCanal = 'VENT' AND c.Estado = 'A'
LEFT JOIN Transacciones.TipoTransaccionCanal t ON t.IdCanal = c.IdCanal AND t.CodigoTipo = o.Tipo;

INSERT @r
SELECT 4, COALESCE(o.Tipo, 'Ambas'), CONCAT(N'Plantilla contable ', x.Codigo, N' vigente'),
       CASE WHEN EXISTS (
            SELECT 1 FROM Contabilidad.PlantillaAsiento p
            JOIN Contabilidad.TiposAsiento ta ON ta.IdTipoAsiento = p.IdTipoAsiento
             AND ta.Estado = 'A' AND ta.EsManual = 0
            WHERE p.CodigoPlantilla = x.Codigo AND p.Estado = 1 AND p.VigenciaDesde <= @Hoy
              AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= @Hoy)) THEN 'LISTO' ELSE 'REVISAR' END,
       N'Plantilla aprobada, activa y de tipo automático (como obtener_plantilla)'
FROM (SELECT o2.Tipo, o2.Plantilla AS Codigo FROM @Ops o2
      UNION ALL SELECT NULL, 'DOT_CAJA') x
LEFT JOIN @Ops o ON o.Tipo = x.Tipo;

-- 4. País de cada agencia activa (Agencia → Ciudad → País).
INSERT @r
SELECT 5, 'Ambas', N'Agencias activas con país activo',
       CASE WHEN SUM(CASE WHEN p.Estado = 'A' THEN 0 ELSE 1 END) = 0 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(COUNT(*), N' agencia(s); sin país activo: ',
              SUM(CASE WHEN p.Estado = 'A' THEN 0 ELSE 1 END))
FROM Organizacion.Agencia a
LEFT JOIN Catalogo.Ciudad ci ON ci.IdCiudad = a.IdCiudad
LEFT JOIN Catalogo.Paises p ON p.CodigoPais = ci.CodigoPais
WHERE a.Estado = 'A';

-- 5. Denominaciones: se reutilizan todas las activas; el billete de $100 debe existir.
INSERT @r
SELECT 6, 'Ambas', N'Denominaciones activas (incluido el billete de $100)',
       CASE WHEN SUM(CASE WHEN d.TipoPieza = 'Billete' AND d.Valor = 100 THEN 1 ELSE 0 END) = 1
            THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(COUNT(*), N' denominación(es) activa(s)')
FROM Catalogo.Denominacion d WHERE d.Estado = 'A';

-- 6. Parámetros institucionales.
INSERT @r
SELECT 7, 'Deposito', N'CAJ_MONTO_ORIGEN_FONDOS vigente y positivo',
       CASE WHEN TRY_CONVERT(decimal(18,2), MAX(v.Valor)) > 0 THEN 'LISTO' ELSE 'DECISION' END,
       COALESCE(N'Valor vigente: ' + MAX(v.Valor), N'Sin valor vigente: lo decide cumplimiento')
FROM @Vigentes v WHERE v.Clave = 'CAJ_MONTO_ORIGEN_FONDOS' AND v.IdAgencia IS NULL;

INSERT @r
SELECT 8, 'Ambas', N'Series obligatorias solo para billetes de $100 (política propuesta)',
       CASE WHEN MAX(v.Valor) IS NULL THEN 'DECISION'
            WHEN REPLACE(MAX(v.Valor), N' ', N'') = N'["100.00"]' THEN 'LISTO' ELSE 'INFO' END,
       CONCAT(COALESCE(N'Valor vigente: ' + MAX(v.Valor), N'Sin valor vigente'),
              CASE WHEN CHARINDEX(N'CAJ10_SERIES_PARAMETRIZADAS',
                        OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))) > 0
                   THEN N'; procedimiento 202612091800 aplicado'
                        + CASE WHEN CHARINDEX(N'CAJ10_SERIES_INGRESOS',
                                    OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))) > 0
                               THEN N'; series en aportes (202612141900) aplicada'
                               ELSE N'; falta 202612141900 (series en aportes)' END
                   ELSE N'; falta la migración 202612091800' END)
FROM @Vigentes v WHERE v.Clave = 'CAJ_SERIES_DENOMINACIONES' AND v.IdAgencia IS NULL;

-- 7. Banderas de habilitación: institucional y por agencia.
INSERT @r
SELECT 9, o.Tipo, CONCAT(o.Bandera, N' (', COALESCE(v.IdAgencia, N'institucional'), N')'),
       CASE WHEN v.Valor = N'true' THEN 'INFO' ELSE 'DECISION' END,
       CASE WHEN v.Valor IS NULL THEN N'Sin valor vigente: la operación responde 404'
            WHEN v.Valor = N'true' THEN N'Habilitada' ELSE N'Apagada' END
FROM @Ops o
LEFT JOIN @Vigentes v ON v.Clave = o.Bandera;

-- 8. Comisiones vigentes en VENT: si las hay, el cobro por SIS debe estar configurado.
INSERT @r
SELECT 10, o.Tipo, N'Cobro de comisiones por SIS (solo si hay comisiones vigentes)',
       CASE WHEN k.Comisiones = 0 OR s.Configurado = 1 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(k.Comisiones, N' comisión(es) vigente(s); Cobro_Comision en SIS: ',
              CASE WHEN s.Configurado = 1 THEN N'sí' ELSE N'no' END)
FROM @Ops o
CROSS APPLY (
    SELECT COUNT(*) AS Comisiones
    FROM Transacciones.ComisionTipoTransaccion a
    JOIN Canal.Canal c ON c.IdCanal = a.IdCanal AND c.CodigoCanal = 'VENT'
    JOIN Transacciones.Comisiones m ON m.IdComision = a.IdComision AND m.Estado = 'A'
    WHERE a.CodigoTipoTransaccion = o.Tipo AND a.Estado = 'A' AND a.VigenciaDesde <= @Hoy
      AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta > @Hoy)) k
CROSS APPLY (
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM Transacciones.TipoTransaccionCanal t
        JOIN Canal.Canal c ON c.IdCanal = t.IdCanal AND c.CodigoCanal = 'SIS' AND c.Estado = 'A'
        WHERE t.CodigoTipo = 'Cobro_Comision' AND t.Permitido = 1) THEN 1 ELSE 0 END AS Configurado) s;

-- 9. Límite de efectivo: sin máximo la ventanilla no avisa del exceso en depósitos.
INSERT @r
SELECT 11, 'Deposito', N'Cajas activas con límite de efectivo',
       'INFO', CONCAT(SUM(CASE WHEN LimiteEfectivoCaja IS NULL THEN 1 ELSE 0 END),
                      N' de ', COUNT(*), N' caja(s) activa(s) sin máximo')
FROM Caja.CajaFisica WHERE Estado = 1;

SELECT DB_NAME() AS Base, @Hoy AS FechaEcuador, Operacion, Requisito, Estado, Detalle
FROM @r ORDER BY Orden, Operacion, Requisito;
