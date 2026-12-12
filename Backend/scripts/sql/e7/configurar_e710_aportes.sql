/* Configuración institucional E7-10 · aporte a certificados y pago de su redención en VENT.
   Requisitos previos (este script los verifica, no los crea):
   - Migraciones 202612081200_e609_aportes y 202612111000_e710_aporte_ventanilla.
   - Plantilla aprobada y vigente de cada fila que se configure (paquete E4-03 AMPLIACION):
       APORTE_CERTIFICADO     Debe 11010510 caja / Haber CAPITAL del subproducto APO001-STD
       APORTE_REDENCION_CAJA  Debe CAPITAL del subproducto / Haber 11010510 caja
     Su aprobación contable está pendiente; ver docs/E7-10-aporte-ventanilla.md.
   Valores en SESSION_CONTEXT (aprobados por la institución, no se inventan aquí):
   - e710_procesamiento_aporte:    código de procesamiento de 6 dígitos del aporte.
   - e710_procesamiento_redencion: código de procesamiento de 6 dígitos del pago de redención.
     Se configura cada fila cuyo código esté presente; al menos uno es obligatorio.
   - e710_prefijo (opcional): si falta, se usa el prefijo común de Depósito y Retiro VENT.
   Las banderas siguen apagadas: habilitarlas es una decisión posterior (E0-09).
   Sin D10 las filas se crean con Permitido=0. Con D10 (migración 202612121400) y la
   bandera de la fila sensible y apagada en todo alcance, la fila queda Permitido=1 (nueva
   o existente): la bandera, que exige aprobación independiente, es el único control.
   Idempotente; rechaza diferencias con filas existentes. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57911, N'Confirme la base destino de E7-10.', 1;

DECLARE @aporte varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e710_procesamiento_aporte'));
DECLARE @redencion varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e710_procesamiento_redencion'));
DECLARE @prefijo varchar(32)=CONVERT(varchar(32),SESSION_CONTEXT(N'e710_prefijo'));
IF (@aporte IS NULL AND @redencion IS NULL)
   OR (@aporte IS NOT NULL AND (DATALENGTH(@aporte)<>6 OR @aporte LIKE '%[^0-9]%'))
   OR (@redencion IS NOT NULL AND (DATALENGTH(@redencion)<>6 OR @redencion LIKE '%[^0-9]%'))
    THROW 57911, N'Faltan los códigos institucionales aprobados de procesamiento (6 dígitos).', 1;

DECLARE @filas TABLE (
    Tipo varchar(40) PRIMARY KEY, Naturaleza char(1), Procesamiento varchar(6),
    Plantilla varchar(30), Movimiento varchar(20), NaturalezaCaja char(1));
INSERT @filas
SELECT f.Tipo, f.Naturaleza, f.Procesamiento, f.Plantilla, f.Movimiento, f.NaturalezaCaja
FROM (VALUES
    ('Aporte_Certificado', 'C', @aporte, 'APORTE_CERTIFICADO', 'DEPOSITO', 'I'),
    ('Redencion_Certificado', 'D', @redencion, 'APORTE_REDENCION_CAJA', 'RETIRO', 'E')
) AS f (Tipo, Naturaleza, Procesamiento, Plantilla, Movimiento, NaturalezaCaja)
WHERE f.Procesamiento IS NOT NULL;

BEGIN TRANSACTION;
DECLARE @vent int=(SELECT IdCanal FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoCanal='VENT' AND Estado='A' AND RequiereJornadaCaja=1);
IF @vent IS NULL OR EXISTS (
    SELECT 1 FROM @filas f
    WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion t
                      WHERE t.CodigoTipo=f.Tipo AND t.Naturaleza=f.Naturaleza
                        AND t.Estado='A' AND t.AfectaSaldo=1))
    THROW 57911, N'Faltan VENT o los tipos de E6-09 activos.', 1;

IF EXISTS (
    SELECT 1 FROM @filas f
    WHERE NOT EXISTS (SELECT 1 FROM Caja.TipoMovimientoCaja m
                      WHERE m.Codigo=f.Movimiento AND m.Naturaleza=f.NaturalezaCaja AND m.Estado='A'))
    THROW 57911, N'Falta el movimiento de caja DEPOSITO o RETIRO activo.', 1;

IF EXISTS (
    SELECT 1 FROM @filas f
    WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p
                      WHERE p.Clave = CASE f.Tipo WHEN 'Aporte_Certificado' THEN 'FUNCION_CAJA_APORTE'
                                                  ELSE 'FUNCION_CAJA_PAGO_REDENCION' END))
   OR CHARINDEX(N'IN (''Retiro'', ''Redencion_Certificado'')',
        OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales', N'TR'))) = 0
    THROW 57911, N'Falta la migración 202612111000_e710_aporte_ventanilla.', 1;

DECLARE @sinPlantilla varchar(30) = (
    SELECT TOP (1) f.Plantilla FROM @filas f
    WHERE NOT EXISTS (
        SELECT 1 FROM Contabilidad.PlantillaAsiento p
        JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=p.IdTipoAsiento
        WHERE p.CodigoPlantilla=f.Plantilla AND p.Estado=1 AND t.Estado='A' AND t.EsManual=0)
    ORDER BY f.Tipo);
IF @sinPlantilla IS NOT NULL
BEGIN
    DECLARE @mensaje nvarchar(200) = CONCAT(N'Falta la plantilla ', @sinPlantilla, N' aprobada (E4-03).');
    THROW 57911, @mensaje, 1;
END;

IF @prefijo IS NULL
    SELECT @prefijo=MIN(PrefijoComprobante)
    FROM Transacciones.TipoTransaccionCanal WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCanal=@vent AND Permitido=1 AND CodigoTipo IN ('Deposito','Retiro')
    HAVING COUNT(*)=2 AND COUNT(PrefijoComprobante)=2
       AND MIN(PrefijoComprobante)=MAX(PrefijoComprobante);

IF @prefijo IS NULL OR DATALENGTH(@prefijo)<>3
   OR @prefijo COLLATE Latin1_General_100_BIN2 LIKE '%[^A-Z]%'
    THROW 57911, N'Falta un prefijo aprobado o común a depósito y retiro de VENT.', 1;

IF EXISTS (
    SELECT 1
    FROM @filas f
    JOIN Transacciones.TipoTransaccionCanal AS c WITH (UPDLOCK,HOLDLOCK)
      ON c.IdCanal=@vent AND c.CodigoTipo=f.Tipo
    WHERE EXISTS (
        SELECT c.CodigoProcesamiento,c.CodigoTipoAsiento,c.CodigoMovimientoCaja,c.PrefijoComprobante
        EXCEPT SELECT f.Procesamiento,f.Plantilla,f.Movimiento,@prefijo))
    THROW 57911, N'La configuración VENT existente de E7-10 difiere de los valores solicitados.', 1;

-- D10: si la bandera de la fila es sensible y no tiene ningún valor 'true' vigente ni
-- programado (en ningún alcance), la fila queda Permitido=1. Desde entonces la bandera,
-- que solo cambia con aprobación independiente (PAR-EDITAR), es el único control para
-- habilitar la operación. Sin D10, o con la bandera encendida, la fila sigue como estaba.
DECLARE @hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
-- COLLATE explicito en las comparaciones: las columnas reales pueden diferir del
-- predeterminado de la base (error 468).
DECLARE @habilitable TABLE (
    Tipo varchar(40) PRIMARY KEY, Clave varchar(60) NOT NULL, Habilitable bit NOT NULL DEFAULT 0);
INSERT @habilitable (Tipo, Clave)
SELECT f.Tipo, CASE f.Tipo WHEN 'Aporte_Certificado' THEN 'FUNCION_CAJA_APORTE'
                    ELSE 'FUNCION_CAJA_PAGO_REDENCION' END
FROM @filas f;
IF OBJECT_ID(N'Parametros.Parametro', N'U') IS NOT NULL
    UPDATE h SET Habilitable = 1
    FROM @habilitable h
    WHERE EXISTS (
        SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK,HOLDLOCK)
        WHERE p.Clave = h.Clave COLLATE Latin1_General_100_BIN2 AND p.EsSensible = 1 AND p.Estado = 'A' AND p.TipoDato = 'Booleano'
          AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK,HOLDLOCK)
                          WHERE v.IdParametro = p.IdParametro AND v.Estado = 'A' AND v.Valor <> 'false'
                            AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @hoy)));

UPDATE c SET Permitido = 1
FROM Transacciones.TipoTransaccionCanal c
JOIN @habilitable h
  ON h.Tipo COLLATE Latin1_General_100_BIN2 = c.CodigoTipo AND h.Habilitable = 1
WHERE c.IdCanal = @vent AND c.Permitido = 0;

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT f.Tipo,@vent,h.Habilitable,f.Procesamiento,f.Plantilla,f.Movimiento,@prefijo
FROM @filas f
JOIN @habilitable h ON h.Tipo = f.Tipo
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal c WITH (UPDLOCK,HOLDLOCK)
    WHERE c.IdCanal=@vent AND c.CodigoTipo=f.Tipo);

SELECT CodigoTipo,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante
FROM Transacciones.TipoTransaccionCanal
WHERE IdCanal=@vent AND CodigoTipo IN ('Aporte_Certificado','Redencion_Certificado')
ORDER BY CodigoTipo;
COMMIT TRANSACTION;
