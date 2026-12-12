/* E7-05 (D-18) · CooperativaDB · Impuesto de comisiones aprobado por acta. NO es una migración.
   CARGAR: carga institucional inicial por acta y con dos personas: porcentaje (TRX_IMPUESTO_COMISION_PORCENTAJE)
   si nunca tuvo valor (en ningún estado, cancelado incluido) y tratamientos de comisiones que nunca tuvieron
   ninguno. Todo cambio posterior va por la API con aprobación E0-08 (PAR-EDITAR, PAR-CANCELAR o PAR-COMISION).
   Deja el evento PAR_VALOR_REGISTRADO con el acta, quien registra y quien aprueba. No toca FUNCION_COMISION_IMPUESTO.
   La cuenta contable va en una versión de plantilla que aprueba Contabilidad (E4-03): este script no la escribe,
   solo muestra el cuerpo para POST /contabilidad/tipos-asiento/{id}/plantillas.
   COMPROBAR: solo lectura. Revisa que TODA comisión cobrable en @Desde (ventanilla y ATM) tenga tratamiento y,
   si alguna es gravada, que haya porcentaje y plantilla aprobados; muestra la solicitud que hay que registrar.
   D10: FUNCION_COMISION_IMPUESTO es sensible y este script ya no la enciende ni la apaga (ACTIVAR y APAGAR se
   rechazan). Se cambia con POST /api/v1/parametros/FUNCION_COMISION_IMPUESTO/valores (PAR-EDITAR) y otra
   persona con parametros:aprobar la aprueba en la bandeja E0-08.
   Una acción por ejecución. Antes: verificar_e705_impuesto.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
DECLARE @FechaActa date = NULL;          -- acta institucional que aprueba los valores
DECLARE @Registra varchar(64) = NULL;    -- user_... de quien registra
DECLARE @Aprueba varchar(64) = NULL;     -- user_... de quien aprobó (otra persona)
DECLARE @Accion varchar(10) = '';        -- CARGAR o COMPROBAR
-- COMPROBAR:
DECLARE @Desde date = NULL;              -- primer día en que se pedirá encender la función
-- CARGAR:
DECLARE @Porcentaje nvarchar(10) = NULL;  -- NULL = no cambiar
DECLARE @PorcentajeDesde date = NULL;
DECLARE @CuentaImpuesto varchar(10) = NULL; -- código contable; NULL = no mostrar el cuerpo
DECLARE @PlantillaDesde date = NULL;
DECLARE @Tratamientos TABLE (IdComision int PRIMARY KEY, CodigoComision varchar(50) COLLATE DATABASE_DEFAULT,
    Tratamiento varchar(10) COLLATE DATABASE_DEFAULT, TarifaIncluye bit NULL, Desde date);
/* GRAVADA exige TarifaIncluye (0 = se suma, 1 = ya incluido); EXENTA y NO_SUJETA van con NULL.
INSERT @Tratamientos VALUES (<IdComision>, '<CodigoComision>', '<GRAVADA|EXENTA|NO_SUJETA>', <0|1|NULL>, '<AAAA-MM-DD>');
*/
/* ===== FIN ===== */
DECLARE @Valores TABLE (Fila int IDENTITY, Clave varchar(60) COLLATE Latin1_General_100_BIN2, IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL,
                        Valor nvarchar(500) COLLATE Latin1_General_100_BIN2, Desde date);

DECLARE @Hoy date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
IF @BaseDestino <> DB_NAME() THROW 57968, N'Confirme la base destino.', 1;
IF @Accion IN ('ACTIVAR', 'APAGAR')
    THROW 57968, N'D10: FUNCION_COMISION_IMPUESTO es sensible. Use COMPROBAR y solicite el cambio por E1-10 (PAR-EDITAR, aprobación E0-08).', 1;
IF ISNULL(@Accion, '') NOT IN ('CARGAR', 'COMPROBAR') THROW 57968, N'Indique la acción.', 1;
IF @Accion = 'CARGAR' AND (@FechaActa IS NULL OR @FechaActa > @Hoy OR ISNULL(@Registra, '') NOT LIKE 'user[_]_%'
   OR ISNULL(@Aprueba, '') NOT LIKE 'user[_]_%' OR @Registra = @Aprueba)
    THROW 57968, N'Complete el acta y dos personas distintas.', 1;
/* IdSolicitud negativo: aprobado por acta. Los positivos son de la cola E0-08. */
DECLARE @Acta bigint = -100000 * CONVERT(bigint, CONVERT(char(8), @FechaActa, 112));

IF @Accion = 'CARGAR' AND @Desde IS NOT NULL THROW 57968, N'@Desde solo se usa con COMPROBAR.', 1;
IF @Accion <> 'CARGAR' AND (COALESCE(@Porcentaje, @CuentaImpuesto) IS NOT NULL OR COALESCE(@PorcentajeDesde, @PlantillaDesde) IS NOT NULL
   OR EXISTS (SELECT 1 FROM @Tratamientos))
    THROW 57968, N'Los valores del impuesto solo se usan con CARGAR.', 1;
IF @Accion = 'CARGAR' AND @Porcentaje IS NULL AND @CuentaImpuesto IS NULL AND NOT EXISTS (SELECT 1 FROM @Tratamientos)
    THROW 57968, N'No hay nada que configurar.', 1;
IF @Porcentaje IS NOT NULL AND (@Porcentaje LIKE '%[^0-9.]%' OR @Porcentaje LIKE '.%' OR @Porcentaje LIKE '%.' OR @Porcentaje LIKE '0[0-9]%'
   OR @Porcentaje LIKE '%.%[0-9][0-9][0-9][0-9][0-9]' OR ISNULL(TRY_CONVERT(decimal(9,4), @Porcentaje), 0) NOT BETWEEN 0.0001 AND 100)
    THROW 57968, N'El porcentaje debe ser mayor que 0 y hasta 100, con 4 decimales como máximo.', 1;

BEGIN TRANSACTION;
IF @Accion = 'COMPROBAR'
BEGIN
    IF @Desde IS NULL OR @Desde <= @Hoy THROW 57968, N'@Desde debe ser posterior a hoy.', 1;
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
    /* No escribe nada: la habilitación funcional es una solicitud E0-08 que aprueba otra persona. */
    SELECT N'POST /api/v1/parametros/FUNCION_COMISION_IMPUESTO/valores' AS Solicitud,
           (SELECT N'true' AS valor, CONVERT(char(10), @Desde, 23) AS vigenciaDesde
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS Cuerpo;
    ROLLBACK;
    PRINT N'LISTO: requisitos del impuesto completos. Registre la solicitud PAR-EDITAR; no se guardó nada.';
    RETURN;
END;

IF EXISTS (SELECT 1 FROM @Tratamientos t LEFT JOIN Transacciones.Comisiones c WITH (UPDLOCK, HOLDLOCK)
           ON c.IdComision = t.IdComision AND c.CodigoComision = t.CodigoComision AND c.Estado = 'A'
           WHERE c.IdComision IS NULL OR t.Desde IS NULL OR t.Desde <= @Hoy
              OR ISNULL(t.Tratamiento, '') NOT IN ('GRAVADA','EXENTA','NO_SUJETA')
              OR (t.Tratamiento = 'GRAVADA' AND t.TarifaIncluye IS NULL) OR (t.Tratamiento <> 'GRAVADA' AND t.TarifaIncluye IS NOT NULL))
    THROW 57968, N'Hay una comisión, un tratamiento o una vigencia no válidos (deben empezar después de hoy).', 1;
/* D10: el acta solo sirve para la carga inicial; si la comisión tuvo algún tratamiento, se cambia con
   PAR-COMISION. Los bloqueos (comisión arriba y rango aquí) serializan la carga con otra carga y con la API. */
IF EXISTS (SELECT 1 FROM @Tratamientos t JOIN Transacciones.ComisionImpuesto i WITH (UPDLOCK, HOLDLOCK)
           ON i.IdComision = t.IdComision)
    THROW 57968, N'D10: la comisión ya tiene tratamiento. Cámbielo por la API (PAR-COMISION, con aprobación E0-08).', 1;
DECLARE @UsadosTrat int = (SELECT COUNT(*) FROM Transacciones.ComisionImpuesto WITH (UPDLOCK, HOLDLOCK)
                           WHERE IdSolicitud <= @Acta AND IdSolicitud > @Acta - 100000);
DECLARE @TratCargados TABLE (IdComisionImpuesto int, IdComision int, Tratamiento varchar(10) COLLATE DATABASE_DEFAULT,
                             TarifaIncluye bit, Desde date, IdSolicitud bigint);
INSERT Transacciones.ComisionImpuesto (IdComision, Tratamiento, TarifaIncluyeImpuesto, VigenciaDesde, IdSolicitud)
OUTPUT inserted.IdComisionImpuesto, inserted.IdComision, inserted.Tratamiento, inserted.TarifaIncluyeImpuesto,
       inserted.VigenciaDesde, inserted.IdSolicitud INTO @TratCargados
SELECT IdComision, Tratamiento, TarifaIncluye, Desde, @Acta - @UsadosTrat - ROW_NUMBER() OVER (ORDER BY IdComision) FROM @Tratamientos;
/* Trazabilidad: el mismo evento que la API para un valor registrado, con el acta y las dos personas. */
INSERT Auditoria.EventoPendiente (IdEvento, CodigoEvento, Contenido)
SELECT NEWID(), 'PAR_VALOR_REGISTRADO',
       (SELECT 'PAR_VALOR_REGISTRADO' AS codigo, @Registra AS sujeto, CAST(NULL AS int) AS idInterno,
               CAST(NULL AS varchar(64)) AS organizacion, JSON_QUERY(N'[]') AS roles, CAST(NULL AS char(3)) AS agencia,
               CAST(NULL AS varchar(64)) AS sesion, CAST(NULL AS varchar(64)) AS origen,
               CONVERT(varchar(36), NEWID()) AS correlacion, 'SSMS_ACTA' AS canal,
               'Transacciones.ComisionImpuesto' AS tipoObjetivo, 'Transacciones.ComisionImpuesto' AS tablaAfectada,
               CAST(NULL AS char(3)) AS agenciaActor, c.IdSolicitud AS idSolicitud, CONVERT(varchar(12), c.IdComision) AS idObjetivo,
               'Exitoso' AS resultado,
               JSON_QUERY((SELECT CONVERT(char(10), @FechaActa, 23) AS acta, @Registra AS solicitante, @Aprueba AS aprobador,
                                  JSON_QUERY(N'[]') AS antes,
                                  JSON_QUERY((SELECT c.IdComisionImpuesto, c.IdComision, c.Tratamiento, c.TarifaIncluye AS TarifaIncluyeImpuesto, CONVERT(char(10), c.Desde, 23) AS VigenciaDesde, c.IdSolicitud FOR JSON PATH, INCLUDE_NULL_VALUES)) AS despues
                           FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)) AS cambios
        FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)
FROM @TratCargados c;
IF @Accion = 'CARGAR' SELECT * FROM @Tratamientos;

IF @CuentaImpuesto IS NOT NULL
BEGIN
    IF @PlantillaDesde IS NULL OR @PlantillaDesde <= @Hoy THROW 57968, N'La plantilla debe empezar después de hoy.', 1;
    DECLARE @IdCuenta int = (SELECT c.IdCuentaContable FROM Contabilidad.CuentasContables c
        WHERE c.CodigoCuenta = @CuentaImpuesto AND c.Estado = 1 AND c.EsImputable = 1 AND LEN(c.CodigoCuenta) IN (4,6,8,10)
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior = c.IdCuentaContable));
    IF @IdCuenta IS NULL THROW 57968, N'La cuenta del impuesto no está activa, no es imputable o no es de último nivel.', 1;
    SELECT DISTINCT N'POST /api/v1/contabilidad/tipos-asiento/' + CONVERT(nvarchar(10), p.IdTipoAsiento) + N'/plantillas' AS Ruta,
        (SELECT 'CUENTAS_COMISION' AS codigoPlantilla, 'Comision con impuesto' AS nombre, CONVERT(char(10), @PlantillaDesde, 23) AS vigenciaDesde,
            JSON_QUERY(N'[{"lado":"DEBITO","origen":"PRODUCTO","base":"COMISION","rol":"CAPITAL"},{"lado":"CREDITO","origen":"COMISION","base":"COMISION"},'
            + N'{"lado":"DEBITO","origen":"PRODUCTO","base":"IMPUESTO","rol":"CAPITAL"},{"lado":"CREDITO","origen":"FIJA","base":"IMPUESTO","cuenta":'
            + CONVERT(nvarchar(10), @IdCuenta) + N'}]') AS lineas
         FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS Cuerpo
    FROM Contabilidad.PlantillaAsiento p WHERE p.CodigoPlantilla = 'CUENTAS_COMISION' AND p.Estado = 1;
    IF @@ROWCOUNT <> 1 THROW 57968, N'Falta la plantilla CUENTAS_COMISION activa o usa más de un tipo de asiento.', 1;
END;
IF @Porcentaje IS NOT NULL
    INSERT @Valores (Clave, Valor, Desde) VALUES ('TRX_IMPUESTO_COMISION_PORCENTAJE', @Porcentaje, @PorcentajeDesde);

/* Como en E1-10, el valor empieza en el futuro. */
IF EXISTS (SELECT 1 FROM @Valores)
BEGIN
    IF EXISTS (SELECT 1 FROM @Valores GROUP BY Clave, IdAgencia HAVING COUNT(*) > 1)
        THROW 57968, N'Hay dos valores para la misma clave y agencia.', 1;
    IF EXISTS (SELECT 1 FROM @Valores x LEFT JOIN Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
               ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave AND p.Estado = 'A'
               WHERE p.IdParametro IS NULL OR x.Valor IS NULL OR x.Desde IS NULL OR x.Desde <= @Hoy
                  OR (x.IdAgencia IS NOT NULL AND (p.AdmiteAgencia = 0 OR NOT EXISTS (
                      SELECT 1 FROM Organizacion.Agencia a WHERE a.IdAgencia = x.IdAgencia AND a.Estado = 'A'))))
        THROW 57968, N'Hay una clave, agencia, valor o vigencia no válidos (deben empezar después de hoy).', 1;
    DECLARE @Plan TABLE (Fila int, IdParametro int, Clave varchar(60) COLLATE DATABASE_DEFAULT, IdAgencia char(3) COLLATE DATABASE_DEFAULT,
                         Valor nvarchar(500) COLLATE DATABASE_DEFAULT, Desde date);
    INSERT @Plan
    SELECT x.Fila, p.IdParametro, p.Clave, x.IdAgencia, x.Valor, x.Desde
    FROM @Valores x
    JOIN Parametros.Parametro p ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave;
    /* D10: el acta solo sirve para la carga inicial. Si el porcentaje tuvo algún valor (en cualquier
       estado, cancelado incluido), todo cambio va por E0-08. */
    IF EXISTS (SELECT 1 FROM @Plan x JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK) ON v.IdParametro = x.IdParametro)
        THROW 57968, N'D10: el porcentaje ya tuvo un valor. Cámbielo por E1-10 (PAR-EDITAR o PAR-CANCELAR, con aprobación E0-08).', 1;
    DECLARE @Usados int = (SELECT COUNT(*) FROM Parametros.ParametroValor WITH (UPDLOCK, HOLDLOCK)
                           WHERE IdSolicitud <= @Acta AND IdSolicitud > @Acta - 100000);
    DECLARE @Cargados TABLE (IdParametroValor int, IdParametro int, IdAgencia char(3) COLLATE DATABASE_DEFAULT,
                             Valor nvarchar(500) COLLATE DATABASE_DEFAULT, Desde date, IdSolicitud bigint);
    INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor, IdSolicitud)
    OUTPUT inserted.IdParametroValor, inserted.IdParametro, inserted.IdAgencia, inserted.Valor, inserted.VigenciaDesde,
           inserted.IdSolicitud INTO @Cargados
    SELECT IdParametro, IdAgencia, Valor, Desde, @Registra, @Acta - @Usados - ROW_NUMBER() OVER (ORDER BY Fila)
    FROM @Plan;
INSERT Auditoria.EventoPendiente (IdEvento, CodigoEvento, Contenido)
SELECT NEWID(), 'PAR_VALOR_REGISTRADO',
       (SELECT 'PAR_VALOR_REGISTRADO' AS codigo, @Registra AS sujeto, CAST(NULL AS int) AS idInterno,
               CAST(NULL AS varchar(64)) AS organizacion, JSON_QUERY(N'[]') AS roles, c.IdAgencia AS agencia,
               CAST(NULL AS varchar(64)) AS sesion, CAST(NULL AS varchar(64)) AS origen,
               CONVERT(varchar(36), NEWID()) AS correlacion, 'SSMS_ACTA' AS canal,
               'Parametros.Parametro' AS tipoObjetivo, 'Parametros.Parametro' AS tablaAfectada,
               CAST(NULL AS char(3)) AS agenciaActor, c.IdSolicitud AS idSolicitud, x.Clave AS idObjetivo,
               'Exitoso' AS resultado,
               JSON_QUERY((SELECT CONVERT(char(10), @FechaActa, 23) AS acta, @Registra AS solicitante, @Aprueba AS aprobador,
                                  JSON_QUERY(N'[]') AS antes,
                                  JSON_QUERY((SELECT c.IdParametroValor, c.IdAgencia, c.Valor, CONVERT(char(10), c.Desde, 23) AS VigenciaDesde, c.IdSolicitud, @Registra AS CreadoPor FOR JSON PATH, INCLUDE_NULL_VALUES)) AS despues
                           FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)) AS cambios
        FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)
FROM @Cargados c JOIN @Plan x ON x.IdParametro = c.IdParametro;
    SELECT x.Clave, x.IdAgencia, x.Valor, x.Desde FROM @Plan x;
END;

IF @Confirmar = 1 BEGIN COMMIT; PRINT N'GUARDADO.'; END
ELSE BEGIN ROLLBACK; PRINT N'ENSAYO: no se guardó nada. Use @Confirmar = 1.'; END;
