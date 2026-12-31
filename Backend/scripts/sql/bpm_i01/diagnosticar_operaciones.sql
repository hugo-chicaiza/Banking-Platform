/* BPM-I01: operaciones en curso y configuracion de cada entidad. SOLO LECTURA (SELECT).
   Ejecutar en SSMS conectado a CooperativaDB, antes de las migraciones, justo antes de
   desplegar y despues de configurar. Funciona con el esquema anterior y con el nuevo.
   Recorre las entidades activas fijando SESSION_CONTEXT solo en esta conexion.
   Devuelve identificadores internos: no incluye nombres ni documentos. */
SET NOCOUNT ON;
DECLARE @hoy date = CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time' AS date);
DECLARE @anterior sql_variant = SESSION_CONTEXT(N'IdEntidad');
DECLARE @bandas TABLE (IdEntidad smallint, Alcance int, Desde decimal(18,2), Hasta decimal(18,2),
    Nivel int, Firmas int, Ponderacion int);
DECLARE @aprobadores TABLE (IdEntidad smallint, IdUsuario int, Nivel int, Ponderacion int, Organo varchar(25), Tope decimal(18,2));
DECLARE @revisiones TABLE (IdEntidad smallint, IdRevision bigint, IdCredito bigint, Tipo varchar(18), Estado varchar(24),
    FechaContable date, Monto decimal(18,2), NivelRequerido int, Firmas int, VotosFavorables int);
DECLARE @solicitudes TABLE (IdEntidad smallint, IdSolicitud bigint, IdTipoCredito int, Monto decimal(18,2),
    VotosFavorables int, EsperaConfirmacion bit, SinRiesgoVigente bit, SinGarante bit);
DECLARE @votantes TABLE (IdEntidad smallint, IdUsuario int, NivelMaximo int, Decisiones int, Ultima datetime2(0));
DECLARE @sobre TABLE (IdEntidad smallint, Valor nvarchar(500));

DECLARE @e smallint = (SELECT MIN(IdEntidad) FROM Organizacion.Entidad WHERE Estado = 'A');
WHILE @e IS NOT NULL
BEGIN
    EXEC sys.sp_set_session_context N'IdEntidad', @e;

    INSERT @bandas
    SELECT @e, c.Alcance, r.Desde, r.Hasta, r.Nivel, r.Firmas, r.Ponderacion
    FROM Credito.Configuracion c
    CROSS APPLY OPENJSON(c.Filas) WITH (Desde decimal(18,2) '$.montoDesde', Hasta decimal(18,2) '$.montoHasta',
        Nivel int '$.nivelJerarquiaMinimo', Firmas int '$.aprobacionesRequeridas', Ponderacion int '$.ponderacionRequerida') r
    WHERE c.IdEntidad = @e AND c.Clase = 'niveles' AND c.VigenciaDesde <= @hoy
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta >= @hoy);

    INSERT @aprobadores
    SELECT @e, r.IdUsuario, r.Nivel, COALESCE(r.Ponderacion, 1), r.Organo, r.Tope
    FROM Credito.Configuracion c
    CROSS APPLY OPENJSON(c.Filas) WITH (IdUsuario int '$.idUsuario', Nivel int '$.nivelJerarquia',
        Ponderacion int '$.ponderacion', Organo varchar(25) '$.organo', Tope decimal(18,2) '$.montoMaximo') r
    WHERE c.IdEntidad = @e AND c.Clase = 'aprobadores' AND c.VigenciaDesde <= @hoy
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta >= @hoy);

    INSERT @revisiones
    SELECT @e, r.IdRevision, r.IdCredito, r.Tipo, r.Estado, r.FechaContable, r.Capital + r.InteresCapitalizado,
           r.NivelRequerido, r.AprobacionesRequeridas,
           (SELECT COUNT(*) FROM Credito.CreditoRevisionVoto v
            WHERE v.IdEntidad = @e AND v.IdRevision = r.IdRevision AND v.Decision = 'APROBAR')
    FROM Credito.CreditoRevisionSolicitud r
    WHERE r.IdEntidad = @e AND r.Estado IN ('PENDIENTE', 'PENDIENTE_APLICACION');

    INSERT @solicitudes
    SELECT @e, s.IdSolicitud, s.IdTipoCredito, s.Monto,
           (SELECT COUNT(*) FROM Credito.CreditoAprobacion a
            WHERE a.IdEntidad = @e AND a.IdSolicitud = s.IdSolicitud AND a.Decision = 'APROBAR'),
           CASE WHEN EXISTS (SELECT 1 FROM Credito.CreditoCondicionesAprobacion k WHERE k.IdEntidad = @e
                AND k.IdSolicitud = s.IdSolicitud AND k.RequiereConfirmacion = 1 AND k.ConfirmadoUTC IS NULL)
                THEN 1 ELSE 0 END,
           CASE WHEN EXISTS (SELECT 1 FROM Clientes.RiesgoCliente rc WHERE rc.IdEntidad = @e
                AND rc.IdCliente = s.IdCliente AND rc.EsVigente = 1
                AND (rc.VigenteHasta IS NULL OR rc.VigenteHasta >= @hoy)) THEN 0 ELSE 1 END,
           CASE WHEN s.IdGarante IS NULL AND NOT EXISTS (SELECT 1 FROM Credito.CreditoGarante g
                WHERE g.IdEntidad = @e AND g.IdSolicitud = s.IdSolicitud AND g.Estado = 'Activo') THEN 1 ELSE 0 END
    FROM Credito.CreditoSolicitud s
    WHERE s.IdEntidad = @e AND s.Estado = 'REVISION_MANUAL';

    INSERT @votantes
    SELECT @e, v.UsuarioID, MAX(v.NivelJerarquia), COUNT(*), MAX(v.FechaUTC)
    FROM (SELECT UsuarioID, NivelJerarquia, FechaUTC FROM Credito.CreditoAprobacion WHERE IdEntidad = @e
          UNION ALL
          SELECT UsuarioID, NivelJerarquia, FechaUTC FROM Credito.CreditoRevisionVoto WHERE IdEntidad = @e) v
    WHERE v.FechaUTC >= DATEADD(MONTH, -6, SYSUTCDATETIME())
    GROUP BY v.UsuarioID;

    INSERT @sobre
    SELECT @e, pv.Valor
    FROM Parametros.Parametro p JOIN Parametros.ParametroValor pv ON pv.IdParametro = p.IdParametro
    WHERE p.Clave = 'CRE_APROBACIONES_SOBRE_MAXIMO' AND pv.IdEntidad = @e AND pv.Estado = 'A'
      AND pv.VigenciaDesde <= @hoy AND (pv.VigenciaHasta IS NULL OR pv.VigenciaHasta >= @hoy);

    SET @e = (SELECT MIN(IdEntidad) FROM Organizacion.Entidad WHERE Estado = 'A' AND IdEntidad > @e);
END;
EXEC sys.sp_set_session_context N'IdEntidad', @anterior;

-- 1. Resumen. Desplegar cuando RevisionesDeHoy = 0 en todas las entidades.
SELECT e.IdEntidad,
    (SELECT COUNT(*) FROM @revisiones r WHERE r.IdEntidad = e.IdEntidad AND r.FechaContable >= @hoy) AS RevisionesDeHoy,
    (SELECT COUNT(*) FROM @revisiones r WHERE r.IdEntidad = e.IdEntidad AND r.FechaContable < @hoy) AS RevisionesVencidas,
    (SELECT COUNT(*) FROM @solicitudes s WHERE s.IdEntidad = e.IdEntidad) AS SolicitudesEnRevision,
    (SELECT COUNT(*) FROM @solicitudes s WHERE s.IdEntidad = e.IdEntidad AND s.VotosFavorables > 0) AS SolicitudesConVotos,
    (SELECT COUNT(*) FROM @bandas b WHERE b.IdEntidad = e.IdEntidad AND b.Alcance = 0) AS BandasGenerales,
    (SELECT COUNT(*) FROM @aprobadores a WHERE a.IdEntidad = e.IdEntidad) AS Aprobadores,
    (SELECT COUNT(*) FROM @aprobadores a WHERE a.IdEntidad = e.IdEntidad AND a.Organo = 'ConsejoAdministracion') AS EnConsejo,
    (SELECT MAX(x.Valor) FROM @sobre x WHERE x.IdEntidad = e.IdEntidad) AS FirmasSobreMaximo
FROM Organizacion.Entidad e WHERE e.Estado = 'A' ORDER BY e.IdEntidad;

-- 2. Refinanciamientos y reestructuraciones abiertos: aplicarlos o rechazarlos antes de desplegar.
SELECT *, CASE WHEN FechaContable < @hoy THEN 'Vencida: pedirla de nuevo' ELSE 'Cerrar antes de desplegar' END AS Accion
FROM @revisiones ORDER BY IdEntidad, FechaContable DESC, IdRevision;

-- 3. Solicitudes en revision. Banda NULL = el monto supera la ultima banda (ira al Consejo) o no tiene banda.
SELECT s.*, b.Desde, b.Hasta, b.Nivel, b.Firmas,
    CASE WHEN b.Nivel IS NOT NULL THEN 'En banda'
         WHEN s.Monto > (SELECT MAX(x.Hasta) FROM @bandas x WHERE x.IdEntidad = s.IdEntidad AND x.Alcance = a.Alcance)
         THEN 'Sobre la ultima banda: Consejo' ELSE 'Sin banda: nadie puede aprobar' END AS Situacion
FROM @solicitudes s
CROSS APPLY (SELECT CASE WHEN EXISTS (SELECT 1 FROM @bandas x WHERE x.IdEntidad = s.IdEntidad AND x.Alcance = s.IdTipoCredito)
    THEN s.IdTipoCredito ELSE 0 END AS Alcance) a
OUTER APPLY (SELECT TOP (1) x.* FROM @bandas x WHERE x.IdEntidad = s.IdEntidad AND x.Alcance = a.Alcance
    AND s.Monto >= x.Desde AND (x.Hasta IS NULL OR s.Monto <= x.Hasta)) b
ORDER BY s.IdEntidad, s.IdSolicitud;

-- 4. Quienes decidieron en los ultimos seis meses. Al configurar `aprobadores`, quien no figure deja de aprobar.
SELECT v.*, CASE WHEN a.IdUsuario IS NULL THEN 'Falta en aprobadores' ELSE 'Configurado' END AS EnAprobadores
FROM @votantes v LEFT JOIN @aprobadores a ON a.IdEntidad = v.IdEntidad AND a.IdUsuario = v.IdUsuario
ORDER BY v.IdEntidad, v.NivelMaximo DESC, v.IdUsuario;

-- 5. Bandas vigentes: personas que las alcanzan. Despues de configurar, ninguna debe decir 'Inalcanzable'.
SELECT b.IdEntidad, b.Alcance, b.Desde, b.Hasta, b.Nivel, b.Firmas, COALESCE(b.Ponderacion, b.Firmas) AS Ponderacion,
    p.Personas, p.Suma,
    CASE WHEN NOT EXISTS (SELECT 1 FROM @aprobadores x WHERE x.IdEntidad = b.IdEntidad) THEN 'Sin aprobadores: rige el rol'
         WHEN p.Personas < b.Firmas OR p.Suma < COALESCE(b.Ponderacion, b.Firmas) THEN 'Inalcanzable'
         ELSE 'Alcanzable' END AS Resultado
FROM @bandas b
CROSS APPLY (SELECT COUNT(*) AS Personas, COALESCE(SUM(a.Ponderacion), 0) AS Suma FROM @aprobadores a
    WHERE a.IdEntidad = b.IdEntidad AND a.Nivel >= b.Nivel AND (a.Tope IS NULL OR a.Tope >= b.Desde)) p
ORDER BY b.IdEntidad, b.Alcance, b.Desde;
