-- multientidad: por-entidad
/* E4-05 (#2357) · Calendario contable de 2027: 365 días, 12 meses abiertos y los feriados
   nacionales. Sin él, desde el corte del 31 de diciembre de 2026 no hay fecha contable.
   Feriados: calendario oficial 2025-2030 del Ministerio de Producción. Un feriado nacional que
   ya esté registrado con las mismas fechas se conserva.
   Repetirla no cambia nada. Una entidad sin calendario lo recibe con la siembra. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58446, N'Confirme la base destino del calendario de 2027.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58446, N'Falta la entidad de la migracion.', 1;
IF OBJECT_ID(N'Contabilidad.FeriadoNacional', N'U') IS NULL
    THROW 58446, N'Aplique antes 202612292000_par_i03_datos_comunes.', 1;

DECLARE @oficial TABLE (
    Nombre varchar(150) COLLATE DATABASE_DEFAULT NOT NULL,
    Desde date NOT NULL PRIMARY KEY, Hasta date NOT NULL, Original date NULL,
    Motivo varchar(200) COLLATE DATABASE_DEFAULT NULL);
INSERT @oficial VALUES
    (N'Año Nuevo', '20270101', '20270101', NULL, NULL),
    (N'Carnaval', '20270208', '20270209', NULL, NULL),
    (N'Viernes Santo', '20270326', '20270326', NULL, NULL),
    (N'Día del Trabajo', '20270430', '20270430', '20270501', N'Cae en sábado; se descansa el viernes'),
    (N'Batalla de Pichincha', '20270524', '20270524', NULL, NULL),
    (N'Primer Grito de Independencia', '20270809', '20270809', '20270810', N'Cae en martes; se descansa el lunes'),
    (N'Independencia de Guayaquil', '20271008', '20271008', '20271009', N'Cae en sábado; se descansa el viernes'),
    (N'Independencia de Cuenca', '20271101', '20271101', '20271103', N'Cae en miércoles; se descansa el lunes'),
    (N'Día de los Difuntos', '20271102', '20271102', NULL, NULL),
    (N'Navidad', '20271225', '20271225', NULL, NULL);

BEGIN TRY
    BEGIN TRANSACTION;

    -- El mismo bloqueo del motor contable, el cierre y los feriados
    DECLARE @recurso nvarchar(255) = CONCAT(N'Contabilidad.ContabilizarAsiento',
        CASE WHEN @entidad <> 1 THEN CONCAT(N':', @entidad) END), @bloqueo int;
    EXEC @bloqueo = sys.sp_getapplock @Resource = @recurso, @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 10000;
    IF @bloqueo < 0
        THROW 58446, N'No se pudo obtener el bloqueo de contabilización.', 1;

    DECLARE @ultimo date, @corte time(0), @dias int;
    SELECT @ultimo = MAX(Fecha), @dias = COALESCE(SUM(CASE WHEN Anio = 2027 THEN 1 ELSE 0 END), 0)
    FROM Contabilidad.FechaContable WHERE IdEntidad = @entidad;
    IF @dias NOT IN (0, 365)
        THROW 58447, N'El calendario de 2027 está incompleto; revíselo antes de cargarlo.', 1;
    IF @dias = 0 AND @ultimo <> '20261231'
        THROW 58447, N'El calendario no termina el 31 de diciembre de 2026.', 1;

    IF @dias = 0 AND @ultimo IS NOT NULL
    BEGIN
        -- Otro feriado nacional en esas fechas lo resuelve una persona
        IF EXISTS (
            SELECT 1 FROM Contabilidad.FeriadoNacional AS n WITH (UPDLOCK, HOLDLOCK)
            JOIN @oficial AS o ON o.Desde <= n.FechaHasta AND o.Hasta >= n.FechaDesde
            WHERE o.Desde <> n.FechaDesde OR o.Hasta <> n.FechaHasta)
            THROW 58448, N'Hay un feriado nacional de 2027 que se cruza con el calendario oficial.', 1;

        -- RegistradoPor = 0: sin usuario, como en la siembra
        INSERT Contabilidad.FeriadoNacional
            (Nombre, FechaDesde, FechaHasta, FechaOriginal, MotivoTraslado, RegistradoPor)
        SELECT o.Nombre, o.Desde, o.Hasta, o.Original, o.Motivo, 0
        FROM @oficial AS o
        WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.FeriadoNacional AS n WHERE n.FechaDesde = o.Desde)
        ORDER BY o.Desde;

        INSERT Contabilidad.Feriado
            (IdEntidad, Nombre, FechaDesde, FechaHasta, FechaOriginal, EsTrasladado, MotivoTraslado,
             FestivaNacional, FestivaLocal, IdCiudad, RegistradoPor, IdFeriadoNacional)
        SELECT @entidad, n.Nombre, n.FechaDesde, n.FechaHasta, n.FechaOriginal,
               CASE WHEN n.FechaOriginal IS NULL THEN 0 ELSE 1 END, n.MotivoTraslado,
               1, 0, NULL, n.RegistradoPor, n.IdFeriadoNacional
        FROM Contabilidad.FeriadoNacional AS n
        WHERE n.FechaHasta >= '20270101' AND n.FechaDesde <= '20271231'
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.Feriado AS f
                          WHERE f.IdEntidad = @entidad AND f.IdFeriadoNacional = n.IdFeriadoNacional)
        ORDER BY n.FechaDesde;

        -- Cada entidad sigue con la hora de corte de su último día
        SELECT @corte = HoraCorte FROM Contabilidad.FechaContable
        WHERE IdEntidad = @entidad AND Fecha = @ultimo;

        INSERT Contabilidad.FechaContable
            (IdEntidad, Fecha, NumeroDiaSemana, NombreDiaSemana, EsFeriado, IdFeriado, HoraCorte)
        SELECT @entidad, d.Fecha, s.Numero,
               CHOOSE(s.Numero, N'Lunes', N'Martes', N'Miércoles', N'Jueves', N'Viernes', N'Sábado', N'Domingo'),
               CASE WHEN f.IdFeriado IS NULL THEN 0 ELSE 1 END, f.IdFeriado, @corte
        FROM (VALUES (0), (1), (2), (3)) AS c(N)
        CROSS JOIN (VALUES (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)) AS x(N)
        CROSS JOIN (VALUES (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)) AS u(N)
        CROSS APPLY (SELECT DATEADD(day, 100 * c.N + 10 * x.N + u.N, CONVERT(date, '20270101')) AS Fecha) AS d
        CROSS APPLY (SELECT DATEDIFF(day, '19000101', d.Fecha) % 7 + 1 AS Numero) AS s
        LEFT JOIN Contabilidad.Feriado AS f
            ON f.IdEntidad = @entidad AND f.FestivaNacional = 1
            AND d.Fecha BETWEEN f.FechaDesde AND f.FechaHasta
        WHERE d.Fecha <= '20271231'
        ORDER BY d.Fecha;

        INSERT Contabilidad.PeriodoContable (IdEntidad, Anio, Mes, Estado)
        SELECT @entidad, 2027, m.Mes, 'ABIERTO'
        FROM (VALUES (1), (2), (3), (4), (5), (6), (7), (8), (9), (10), (11), (12)) AS m(Mes)
        WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable AS p
                          WHERE p.IdEntidad = @entidad AND p.Anio = 2027 AND p.Mes = m.Mes)
        ORDER BY m.Mes;

        IF (SELECT COUNT(*) FROM Contabilidad.FechaContable
            WHERE IdEntidad = @entidad AND Anio = 2027) <> 365
           OR (SELECT COUNT(*) FROM Contabilidad.PeriodoContable
               WHERE IdEntidad = @entidad AND Anio = 2027) <> 12
           OR EXISTS (SELECT 1 FROM @oficial AS o
                      JOIN Contabilidad.FechaContable AS d
                        ON d.IdEntidad = @entidad AND d.Fecha BETWEEN o.Desde AND o.Hasta
                      WHERE d.EsDiaContable = 1)
            THROW 58447, N'El calendario de 2027 no quedó completo.', 1;
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
