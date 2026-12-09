/* E7-02 · CooperativaDB · Carga inicial de horarios de caja aprobados por acta. NO es una migración.
   Los cambios posteriores van por E1-10 (con aprobación E0-08). No activa la función.
   Después: verificar_e702_horarios.sql y activar_e702_horarios.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
DECLARE @FechaActa date = NULL;          -- acta institucional que aprueba los valores
DECLARE @Registra varchar(64) = NULL;    -- user_... de quien registra
DECLARE @Aprueba varchar(64) = NULL;     -- user_... de quien aprobó (otra persona)
DECLARE @Valores TABLE (Fila int IDENTITY, Clave varchar(60) COLLATE Latin1_General_100_BIN2, IdAgencia char(3) COLLATE DATABASE_DEFAULT NULL,
                        Valor nvarchar(500) COLLATE Latin1_General_100_BIN2, Desde date);
/* Una fila por clave y alcance. IdAgencia NULL = toda la institución.
   Horario: CERRADO, o HH:MM-HH:MM con varios tramos separados por coma.
   Excepciones (CAJ_HORARIO_EXCEPCIONES): ["AAAA-MM-DD <horario>", ...], lista completa.
INSERT @Valores (Clave, IdAgencia, Valor, Desde) VALUES
    ('CAJ_HORARIO_LUNES',       NULL,  N'<horario>', '<AAAA-MM-DD>'),
    ... MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO y FERIADO ...
    ('CAJ_HORARIO_EXCEPCIONES', '<agencia>', N'["<AAAA-MM-DD> <horario>"]', '<AAAA-MM-DD>');
*/
/* ===== FIN ===== */

DECLARE @Hoy date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time');
IF @BaseDestino <> DB_NAME() THROW 57967, N'Confirme la base destino.', 1;
IF @FechaActa IS NULL OR @FechaActa > @Hoy OR ISNULL(@Registra, '') NOT LIKE 'user[_]_%'
   OR ISNULL(@Aprueba, '') NOT LIKE 'user[_]_%' OR @Registra = @Aprueba
    THROW 57967, N'Complete el acta y dos personas distintas.', 1;
/* IdSolicitud negativo: aprobado por acta. Los positivos son de la cola E0-08. */
DECLARE @Acta bigint = -100000 * CONVERT(bigint, CONVERT(char(8), @FechaActa, 112));

IF EXISTS (SELECT 1 FROM @Valores WHERE Clave NOT LIKE 'CAJ[_]HORARIO[_]%')
    THROW 57967, N'Solo se admiten claves CAJ_HORARIO_.', 1;
IF EXISTS (SELECT 1 FROM @Valores WHERE Clave = 'CAJ_HORARIO_EXCEPCIONES' AND (ISJSON(Valor) = 0 OR LEFT(Valor, 1) <> '['))
    THROW 57967, N'Las excepciones deben ser una lista JSON.', 1;

DECLARE @Horarios TABLE (Id int IDENTITY, Fila int, Fecha varchar(10) NULL, Horario nvarchar(500) COLLATE Latin1_General_100_BIN2);
INSERT @Horarios (Fila, Horario) SELECT Fila, Valor FROM @Valores WHERE Clave <> 'CAJ_HORARIO_EXCEPCIONES';
INSERT @Horarios (Fila, Fecha, Horario)
SELECT x.Fila, LEFT(j.value, 10), SUBSTRING(j.value, 12, 500)
FROM (SELECT Fila, CASE WHEN Clave = 'CAJ_HORARIO_EXCEPCIONES' THEN Valor ELSE N'[]' END AS Valor FROM @Valores) x
CROSS APPLY OPENJSON(x.Valor) j;
IF EXISTS (SELECT 1 FROM (SELECT Fila, CASE WHEN Clave = 'CAJ_HORARIO_EXCEPCIONES' THEN Valor ELSE N'[]' END AS Valor FROM @Valores) x
           CROSS APPLY OPENJSON(x.Valor) j
           WHERE j.type <> 1 OR SUBSTRING(j.value + N'#', 11, 1) <> N' '
              OR j.value NOT LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] %' OR TRY_CONVERT(date, LEFT(j.value, 10), 23) IS NULL)
   OR EXISTS (SELECT 1 FROM @Horarios WHERE Fecha IS NOT NULL GROUP BY Fila, Fecha HAVING COUNT(*) > 1)
    THROW 57967, N'Hay una excepción con la fecha mal escrita o repetida.', 1;
IF EXISTS (
    SELECT 1 FROM (
        SELECT t.value AS Tramo, TRY_CONVERT(time(0), LEFT(t.value, 5)) AS Ini, TRY_CONVERT(time(0), RIGHT(t.value, 5)) AS Fin,
               LAG(TRY_CONVERT(time(0), RIGHT(t.value, 5))) OVER (PARTITION BY h.Id ORDER BY CONVERT(int, t.[key])) AS FinPrevio
        FROM @Horarios h
        CROSS APPLY OPENJSON(N'["' + REPLACE(STRING_ESCAPE(h.Horario, 'json'), N',', N'","') + N'"]') t
        WHERE h.Horario <> N'CERRADO') z
    WHERE DATALENGTH(Tramo) <> 22 OR Tramo NOT LIKE '[0-2][0-9]:[0-5][0-9]-[0-2][0-9]:[0-5][0-9]'
       OR Ini IS NULL OR Fin IS NULL OR Ini >= Fin OR Ini < FinPrevio)
    THROW 57967, N'Hay un horario mal escrito, desordenado o con tramos cruzados.', 1;

BEGIN TRANSACTION;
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
