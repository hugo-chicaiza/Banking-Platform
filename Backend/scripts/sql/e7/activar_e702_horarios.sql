/* E7-02 · CooperativaDB · Enciende FUNCION_CAJA_HORARIO por agencia. NO es una migración.
   Solo si cada agencia tiene los ocho horarios vigentes y aprobados (E0-08 o acta).
   Para apagar: valor 'false' por E1-10, o @Valor = 'false' aquí. Conviene empezar con una agencia. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
DECLARE @FechaActa date = NULL;          -- acta institucional que aprueba los valores
DECLARE @Registra varchar(64) = NULL;    -- user_... de quien registra
DECLARE @Aprueba varchar(64) = NULL;     -- user_... de quien aprobó (otra persona)
DECLARE @Desde date = NULL;              -- primer día con horario obligatorio
DECLARE @Valor nvarchar(5) = N'true';
DECLARE @Agencias TABLE (IdAgencia char(3) COLLATE DATABASE_DEFAULT PRIMARY KEY);
-- INSERT @Agencias VALUES ('<agencia>');
/* ===== FIN ===== */

DECLARE @Hoy date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
IF @BaseDestino <> DB_NAME() THROW 57967, N'Confirme la base destino.', 1;
IF @FechaActa IS NULL OR @FechaActa > @Hoy OR ISNULL(@Registra, '') NOT LIKE 'user[_]_%'
   OR ISNULL(@Aprueba, '') NOT LIKE 'user[_]_%' OR @Registra = @Aprueba
    THROW 57967, N'Complete el acta y dos personas distintas.', 1;
/* IdSolicitud negativo: aprobado por acta. Los positivos son de la cola E0-08. */
DECLARE @Acta bigint = -100000 * CONVERT(bigint, CONVERT(char(8), @FechaActa, 112));
IF @Valor NOT IN (N'true', N'false') OR NOT EXISTS (SELECT 1 FROM @Agencias)
    THROW 57967, N'Indique las agencias.', 1;
BEGIN TRANSACTION;
IF @Valor = N'true' AND EXISTS (
    SELECT 1 FROM @Agencias a
    CROSS JOIN (VALUES ('LUNES'),('MARTES'),('MIERCOLES'),('JUEVES'),('VIERNES'),('SABADO'),('DOMINGO'),('FERIADO')) d(Dia)
    OUTER APPLY (
        SELECT TOP (1) v.IdSolicitud
        FROM Parametros.Parametro p WITH (HOLDLOCK)
        JOIN Parametros.ParametroValor v WITH (HOLDLOCK) ON v.IdParametro = p.IdParametro
        WHERE p.Clave = 'CAJ_HORARIO_' + d.Dia AND p.Estado = 'A' AND v.Estado = 'A' AND v.VigenciaDesde <= @Desde
          AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Desde) AND (v.IdAgencia = a.IdAgencia OR v.IdAgencia IS NULL)
        ORDER BY CASE WHEN v.IdAgencia IS NULL THEN 1 ELSE 0 END, v.VigenciaDesde DESC) h
    WHERE h.IdSolicitud IS NULL)
    THROW 57967, N'Faltan horarios vigentes y aprobados. Revise verificar_e702_horarios.sql.', 1;
IF @Valor = N'true' AND EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = 'CAJ_HORARIO_EXCEPCIONES' AND v.Estado = 'A' AND v.IdSolicitud IS NULL
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Desde)
      AND (v.IdAgencia IS NULL OR v.IdAgencia IN (SELECT IdAgencia FROM @Agencias)))
    THROW 57967, N'Hay excepciones sin aprobación.', 1;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE Fecha = @Desde)
    THROW 57967, N'El calendario contable no tiene la fecha de inicio.', 1;
DECLARE @Valores TABLE (Fila int IDENTITY, Clave varchar(60) COLLATE Latin1_General_100_BIN2, IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL,
                        Valor nvarchar(500) COLLATE Latin1_General_100_BIN2, Desde date);
INSERT @Valores (Clave, IdAgencia, Valor, Desde) SELECT 'FUNCION_CAJA_HORARIO', IdAgencia, @Valor, @Desde FROM @Agencias;

/* Mismas reglas de E1-10: empieza en el futuro, sin valores iguales o posteriores, y cierra el anterior. */
IF NOT EXISTS (SELECT 1 FROM @Valores) THROW 57967, N'No hay valores que cargar.', 1;
IF EXISTS (SELECT 1 FROM @Valores GROUP BY Clave, IdAgencia HAVING COUNT(*) > 1)
    THROW 57967, N'Hay dos valores para la misma clave y agencia.', 1;
IF EXISTS (SELECT 1 FROM @Valores x LEFT JOIN Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
           ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave AND p.Estado = 'A'
           WHERE p.IdParametro IS NULL OR x.Valor IS NULL OR x.Desde IS NULL OR x.Desde <= @Hoy
              OR (x.IdAgencia IS NOT NULL AND (p.AdmiteAgencia = 0 OR NOT EXISTS (
                  SELECT 1 FROM Organizacion.Agencia a WHERE a.IdAgencia = x.IdAgencia AND a.Estado = 'A'))))
    THROW 57967, N'Hay una clave, agencia, valor o vigencia no válidos (deben empezar después de hoy).', 1;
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
    THROW 57967, N'Ya existe un valor con inicio igual o posterior; cancélelo con E1-10.', 1;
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
