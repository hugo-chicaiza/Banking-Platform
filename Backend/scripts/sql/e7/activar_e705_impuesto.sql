/* E7-05 (D-18) · CooperativaDB · Enciende FUNCION_COMISION_IMPUESTO. NO es una migración.
   Solo si TODA comisión cobrable en @Desde (ventanilla y ATM) tiene tratamiento y, si alguna es gravada,
   hay porcentaje y plantilla aprobados. Para apagar: 'false' por E1-10 o @Valor = 'false' aquí. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
DECLARE @FechaActa date = NULL;          -- acta institucional que aprueba los valores
DECLARE @Registra varchar(64) = NULL;    -- user_... de quien registra
DECLARE @Aprueba varchar(64) = NULL;     -- user_... de quien aprobó (otra persona)
DECLARE @Desde date = NULL;              -- primer día con impuesto
DECLARE @Valor nvarchar(5) = N'true';
/* ===== FIN ===== */

DECLARE @Hoy date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
IF @BaseDestino <> DB_NAME() THROW 57968, N'Confirme la base destino.', 1;
IF @FechaActa IS NULL OR @FechaActa > @Hoy OR ISNULL(@Registra, '') NOT LIKE 'user[_]_%'
   OR ISNULL(@Aprueba, '') NOT LIKE 'user[_]_%' OR @Registra = @Aprueba
    THROW 57968, N'Complete el acta y dos personas distintas.', 1;
/* IdSolicitud negativo: aprobado por acta. Los positivos son de la cola E0-08. */
DECLARE @Acta bigint = -100000 * CONVERT(bigint, CONVERT(char(8), @FechaActa, 112));
IF @Valor NOT IN (N'true', N'false') THROW 57968, N'El valor debe ser true o false.', 1;
BEGIN TRANSACTION;
IF @Valor = N'true'
BEGIN
    IF NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE Fecha = @Desde AND EsDiaContable = 1)
        THROW 57968, N'El inicio debe ser un día contable del calendario.', 1;
    DECLARE @Cobrables TABLE (IdComision int, Tratamiento varchar(10) COLLATE DATABASE_DEFAULT);
    INSERT @Cobrables SELECT IdComision, Tratamiento FROM (
    SELECT DISTINCT c.IdComision, c.CodigoComision, ca.CodigoCanal, i.IdComisionImpuesto, i.Tratamiento, i.TarifaIncluyeImpuesto, i.VigenciaDesde, i.IdSolicitud
    FROM Transacciones.Comisiones c
    JOIN Transacciones.ComisionValor v ON v.IdComision = c.IdComision AND v.VigenciaDesde <= @Desde AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta > @Desde)
    JOIN Transacciones.ComisionTipoTransaccion a ON a.IdComision = c.IdComision AND a.IdCanal = c.IdCanal AND a.Estado = 'A'
     AND a.VigenciaDesde <= @Desde AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta > @Desde)
    JOIN Canal.Canal ca ON ca.IdCanal = c.IdCanal
    LEFT JOIN Transacciones.ComisionImpuesto i ON i.IdComision = c.IdComision AND i.VigenciaDesde <= @Desde AND (i.VigenciaHasta IS NULL OR i.VigenciaHasta > @Desde)
    WHERE c.Estado = 'A') x;
    IF NOT EXISTS (SELECT 1 FROM @Cobrables) THROW 57968, N'No hay comisiones cobrables en esa fecha.', 1;
    IF EXISTS (SELECT 1 FROM @Cobrables WHERE Tratamiento IS NULL)
        THROW 57968, N'Hay comisiones cobrables sin tratamiento. Revise verificar_e705_impuesto.sql.', 1;
    IF EXISTS (SELECT 1 FROM @Cobrables WHERE Tratamiento = 'GRAVADA')
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
            WHERE p.Clave = 'TRX_IMPUESTO_COMISION_PORCENTAJE' AND p.Estado = 'A' AND v.Estado = 'A' AND v.IdAgencia IS NULL
              AND v.IdSolicitud IS NOT NULL AND v.VigenciaDesde <= @Desde AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Desde))
            THROW 57968, N'Falta el porcentaje vigente y aprobado.', 1;
        IF 2 <> (SELECT COUNT(DISTINCT d.TipoMovimiento) FROM (SELECT TOP (1) p.IdPlantillaAsiento, p.Version, p.VigenciaDesde, p.AprobadoPor FROM Contabilidad.PlantillaAsiento p
    JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = p.IdTipoAsiento AND t.Estado = 'A' AND t.EsManual = 0
    WHERE p.CodigoPlantilla = 'CUENTAS_COMISION' AND p.Estado = 1 AND p.VigenciaDesde <= @Desde AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= @Desde)
    ORDER BY p.VigenciaDesde DESC, p.Version DESC) p
                 JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento = p.IdPlantillaAsiento AND d.ComponenteImporte = 'IMPUESTO'
                 WHERE p.AprobadoPor IS NOT NULL)
            THROW 57968, N'La plantilla vigente de la comisión no contabiliza el impuesto o no está aprobada.', 1;
    END;
    /* Después del corte del día anterior la fecha contable ya es la de inicio: esos cobros se rechazan
       con IMPUESTO_VIGENCIA_INCOMPATIBLE hasta medianoche (todo el fin de semana si lo hay). Afecta al ATM. */
    PRINT N'AVISO: entre el corte del día hábil anterior y el inicio, se rechazan las operaciones con comisión (incluido ATM).';
END;
DECLARE @Valores TABLE (Fila int IDENTITY, Clave varchar(60) COLLATE Latin1_General_100_BIN2, IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL,
                        Valor nvarchar(500) COLLATE Latin1_General_100_BIN2, Desde date);
INSERT @Valores (Clave, Valor, Desde) VALUES ('FUNCION_COMISION_IMPUESTO', @Valor, @Desde);

/* Mismas reglas de E1-10: empieza en el futuro, sin valores iguales o posteriores, y cierra el anterior. */
IF NOT EXISTS (SELECT 1 FROM @Valores) THROW 57968, N'No hay valores que cargar.', 1;
IF EXISTS (SELECT 1 FROM @Valores GROUP BY Clave, IdAgencia HAVING COUNT(*) > 1)
    THROW 57968, N'Hay dos valores para la misma clave y agencia.', 1;
IF EXISTS (SELECT 1 FROM @Valores x LEFT JOIN Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
           ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave AND p.Estado = 'A'
           WHERE p.IdParametro IS NULL OR x.Valor IS NULL OR x.Desde IS NULL OR x.Desde <= @Hoy
              OR (x.IdAgencia IS NOT NULL AND (p.AdmiteAgencia = 0 OR NOT EXISTS (
                  SELECT 1 FROM Organizacion.Agencia a WHERE a.IdAgencia = x.IdAgencia AND a.Estado = 'A'))))
    THROW 57968, N'Hay una clave, agencia, valor o vigencia no válidos (deben empezar después de hoy).', 1;
DECLARE @Plan TABLE (Fila int, IdParametro int, IdAgencia char(3) COLLATE DATABASE_DEFAULT, Valor nvarchar(500) COLLATE DATABASE_DEFAULT,
                     Desde date, IdAnterior int, HastaAnterior date);
INSERT @Plan
SELECT x.Fila, p.IdParametro, x.IdAgencia, x.Valor, x.Desde, v.IdParametroValor, v.VigenciaHasta
FROM @Valores x
JOIN Parametros.Parametro p ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave
LEFT JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
  ON v.IdParametro = p.IdParametro AND ISNULL(v.IdAgencia, '') = ISNULL(x.IdAgencia, '') AND v.Estado = 'A'
 AND v.VigenciaDesde < x.Desde AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= x.Desde);
IF EXISTS (SELECT 1 FROM @Plan x JOIN Parametros.ParametroValor v ON v.IdParametro = x.IdParametro
           AND ISNULL(v.IdAgencia, '') = ISNULL(x.IdAgencia, '') AND v.Estado = 'A' AND v.VigenciaDesde >= x.Desde)
    THROW 57968, N'Ya existe un valor con inicio igual o posterior; cancélelo con E1-10.', 1;
UPDATE v SET VigenciaHasta = DATEADD(day, -1, x.Desde)
FROM Parametros.ParametroValor v JOIN @Plan x ON x.IdAnterior = v.IdParametroValor;
DECLARE @Usados int = (SELECT COUNT(*) FROM Parametros.ParametroValor WITH (UPDLOCK, HOLDLOCK)
                       WHERE IdSolicitud <= @Acta AND IdSolicitud > @Acta - 100000);
INSERT Parametros.ParametroValor
    (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor, IdSolicitud, IdValorAnterior, VigenciaHastaAnterior)
SELECT IdParametro, IdAgencia, Valor, Desde, @Registra, @Acta - @Usados - ROW_NUMBER() OVER (ORDER BY Fila),
       IdAnterior, HastaAnterior
FROM @Plan;
SELECT p.Clave, x.IdAgencia, x.Valor, x.Desde FROM @Plan x JOIN Parametros.Parametro p ON p.IdParametro = x.IdParametro;

IF @Confirmar = 1 BEGIN COMMIT; PRINT N'GUARDADO.'; END
ELSE BEGIN ROLLBACK; PRINT N'ENSAYO: no se guardó nada. Use @Confirmar = 1.'; END;
