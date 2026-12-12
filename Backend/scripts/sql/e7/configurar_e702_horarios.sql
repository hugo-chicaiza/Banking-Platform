/* E7-02 · CooperativaDB · Horarios de caja aprobados por acta. NO es una migración.
   CARGAR: carga institucional inicial de los horarios (CAJ_HORARIO_*), por acta y con dos personas. Solo
   para una clave que nunca tuvo valor (en ningún alcance ni estado, cancelados incluidos): todo cambio
   posterior, incluido un horario propio de agencia, va por E1-10 (PAR-EDITAR o PAR-CANCELAR, con
   aprobación E0-08). Deja el evento PAR_VALOR_REGISTRADO con el acta, quien registra y quien aprueba.
   No toca FUNCION_CAJA_HORARIO.
   COMPROBAR: solo lectura. Revisa que cada agencia tenga los ocho horarios vigentes y aprobados (E0-08 o
   acta) en @Desde y muestra la solicitud que hay que registrar. Conviene empezar con una agencia.
   D10: FUNCION_CAJA_HORARIO es sensible y este script ya no la enciende ni la apaga (ACTIVAR y APAGAR se
   rechazan). Se cambia con POST /api/v1/parametros/FUNCION_CAJA_HORARIO/valores (PAR-EDITAR) y otra
   persona con parametros:aprobar la aprueba en la bandeja E0-08.
   Una acción por ejecución. Antes: verificar_e702_horarios.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
/* ===== COMPLETAR ===== */
DECLARE @BaseDestino sysname = N'';      -- nombre exacto de la base
DECLARE @Confirmar bit = 0;              -- 0 = ensayo (revierte); 1 = guarda
DECLARE @FechaActa date = NULL;          -- acta institucional que aprueba los valores
DECLARE @Registra varchar(64) = NULL;    -- user_... de quien registra
DECLARE @Aprueba varchar(64) = NULL;     -- user_... de quien aprobó (otra persona)
DECLARE @Accion varchar(10) = '';         -- CARGAR o COMPROBAR
-- COMPROBAR:
DECLARE @Desde date = NULL;              -- primer día en que se pedirá encender la función
DECLARE @Agencias TABLE (IdAgencia char(3) COLLATE DATABASE_DEFAULT PRIMARY KEY);
-- INSERT @Agencias VALUES ('<agencia>');
-- CARGAR:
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
IF @Accion IN ('ACTIVAR', 'APAGAR')
    THROW 57967, N'D10: FUNCION_CAJA_HORARIO es sensible. Use COMPROBAR y solicite el cambio por E1-10 (PAR-EDITAR, aprobación E0-08).', 1;
IF ISNULL(@Accion, '') NOT IN ('CARGAR', 'COMPROBAR') THROW 57967, N'Indique la acción.', 1;
IF @Accion = 'CARGAR' AND (@FechaActa IS NULL OR @FechaActa > @Hoy OR ISNULL(@Registra, '') NOT LIKE 'user[_]_%'
   OR ISNULL(@Aprueba, '') NOT LIKE 'user[_]_%' OR @Registra = @Aprueba)
    THROW 57967, N'Complete el acta y dos personas distintas.', 1;
/* IdSolicitud negativo: aprobado por acta. Los positivos son de la cola E0-08. */
DECLARE @Acta bigint = -100000 * CONVERT(bigint, CONVERT(char(8), @FechaActa, 112));

IF @Accion = 'CARGAR' AND (@Desde IS NOT NULL OR EXISTS (SELECT 1 FROM @Agencias))
    THROW 57967, N'CARGAR solo usa @Valores.', 1;
IF @Accion <> 'CARGAR' AND EXISTS (SELECT 1 FROM @Valores) THROW 57967, N'@Valores solo se usa con CARGAR.', 1;
IF @Accion <> 'CARGAR' AND NOT EXISTS (SELECT 1 FROM @Agencias) THROW 57967, N'Indique las agencias.', 1;

IF EXISTS (SELECT 1 FROM @Valores WHERE Clave NOT IN ('CAJ_HORARIO_LUNES', 'CAJ_HORARIO_MARTES', 'CAJ_HORARIO_MIERCOLES',
           'CAJ_HORARIO_JUEVES', 'CAJ_HORARIO_VIERNES', 'CAJ_HORARIO_SABADO', 'CAJ_HORARIO_DOMINGO', 'CAJ_HORARIO_FERIADO',
           'CAJ_HORARIO_EXCEPCIONES'))
    THROW 57967, N'Solo se admiten las nueve claves CAJ_HORARIO_ del horario.', 1;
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
IF @Accion = 'COMPROBAR' AND (@Desde IS NULL OR @Desde <= @Hoy)
    THROW 57967, N'@Desde debe ser posterior a hoy.', 1;
IF @Accion = 'COMPROBAR' AND EXISTS (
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
IF @Accion = 'COMPROBAR' AND EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = 'CAJ_HORARIO_EXCEPCIONES' AND v.Estado = 'A' AND v.IdSolicitud IS NULL
      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= @Desde)
      AND (v.IdAgencia IS NULL OR v.IdAgencia IN (SELECT IdAgencia FROM @Agencias)))
    THROW 57967, N'Hay excepciones sin aprobación.', 1;
IF @Accion <> 'CARGAR' AND NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE Fecha = @Desde)
    THROW 57967, N'El calendario contable no tiene la fecha de inicio.', 1;
IF @Accion = 'COMPROBAR'
BEGIN
    /* No escribe nada: la habilitación funcional es una solicitud E0-08 que aprueba otra persona. */
    SELECT a.IdAgencia, N'POST /api/v1/parametros/FUNCION_CAJA_HORARIO/valores' AS Solicitud,
           (SELECT N'true' AS valor, CONVERT(char(10), @Desde, 23) AS vigenciaDesde, a.IdAgencia AS idAgencia
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS Cuerpo
    FROM @Agencias a ORDER BY a.IdAgencia;
    ROLLBACK;
    PRINT N'LISTO: horarios completos y aprobados. Registre la solicitud PAR-EDITAR; no se guardó nada.';
    RETURN;
END;

/* Como en E1-10, el valor empieza en el futuro. */
IF NOT EXISTS (SELECT 1 FROM @Valores) THROW 57967, N'No hay valores que cargar.', 1;
IF EXISTS (SELECT 1 FROM @Valores GROUP BY Clave, IdAgencia HAVING COUNT(*) > 1)
    THROW 57967, N'Hay dos valores para la misma clave y agencia.', 1;
IF EXISTS (SELECT 1 FROM @Valores x LEFT JOIN Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
           ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave AND p.Estado = 'A'
           WHERE p.IdParametro IS NULL OR x.Valor IS NULL OR x.Desde IS NULL OR x.Desde <= @Hoy
              OR (x.IdAgencia IS NOT NULL AND (p.AdmiteAgencia = 0 OR NOT EXISTS (
                  SELECT 1 FROM Organizacion.Agencia a WHERE a.IdAgencia = x.IdAgencia AND a.Estado = 'A'))))
    THROW 57967, N'Hay una clave, agencia, valor o vigencia no válidos (deben empezar después de hoy).', 1;
DECLARE @Plan TABLE (Fila int, IdParametro int, Clave varchar(60) COLLATE DATABASE_DEFAULT, IdAgencia char(3) COLLATE DATABASE_DEFAULT,
                     Valor nvarchar(500) COLLATE DATABASE_DEFAULT, Desde date);
INSERT @Plan
SELECT x.Fila, p.IdParametro, p.Clave, x.IdAgencia, x.Valor, x.Desde
FROM @Valores x
JOIN Parametros.Parametro p ON p.Clave COLLATE Latin1_General_100_BIN2 = x.Clave;
/* D10: el acta solo sirve para la carga inicial. Si la clave tuvo algún valor (en cualquier alcance o
   estado, cancelado incluido), todo cambio va por E0-08: así el acta no sustituye un horario aprobado,
   no reemplaza uno cancelado ni pone un horario de agencia encima del institucional. Los bloqueos
   (definición arriba y rango de valores aquí) serializan la carga con otra carga y con la API. */
IF EXISTS (SELECT 1 FROM @Plan x JOIN Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK) ON v.IdParametro = x.IdParametro)
    THROW 57967, N'D10: esa clave ya tuvo un valor. Cámbiela por E1-10 (PAR-EDITAR o PAR-CANCELAR, con aprobación E0-08).', 1;
DECLARE @Usados int = (SELECT COUNT(*) FROM Parametros.ParametroValor WITH (UPDLOCK, HOLDLOCK)
                       WHERE IdSolicitud <= @Acta AND IdSolicitud > @Acta - 100000);
DECLARE @Cargados TABLE (IdParametroValor int, IdParametro int, IdAgencia char(3) COLLATE DATABASE_DEFAULT,
                         Valor nvarchar(500) COLLATE DATABASE_DEFAULT, Desde date, IdSolicitud bigint);
INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor, IdSolicitud)
OUTPUT inserted.IdParametroValor, inserted.IdParametro, inserted.IdAgencia, inserted.Valor, inserted.VigenciaDesde,
       inserted.IdSolicitud INTO @Cargados
SELECT IdParametro, IdAgencia, Valor, Desde, @Registra, @Acta - @Usados - ROW_NUMBER() OVER (ORDER BY Fila)
FROM @Plan;
/* Trazabilidad: el mismo evento que la API (PAR_VALOR_REGISTRADO), con el acta y las dos personas. */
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
                                  JSON_QUERY((SELECT c.IdParametroValor, c.IdAgencia, c.Valor,
                                                     CONVERT(char(10), c.Desde, 23) AS VigenciaDesde, c.IdSolicitud,
                                                     @Registra AS CreadoPor FOR JSON PATH, INCLUDE_NULL_VALUES)) AS despues
                           FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)) AS cambios
        FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES)
FROM @Cargados c JOIN @Plan x ON x.IdParametro = c.IdParametro AND ISNULL(x.IdAgencia, '') = ISNULL(c.IdAgencia, '');
SELECT x.Clave, x.IdAgencia, x.Valor, x.Desde FROM @Plan x;

IF @Confirmar = 1 BEGIN COMMIT; PRINT N'GUARDADO.'; END
ELSE BEGIN ROLLBACK; PRINT N'ENSAYO: no se guardó nada. Use @Confirmar = 1.'; END;
