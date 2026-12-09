/* E7-02 · Parámetros E0-09 del horario de apertura de caja.
   Los horarios nacen SIN valor: los define la institución. FUNCION_CAJA_HORARIO nace en
   'false', así que aplicar esta migración no cambia la apertura. Todos admiten agencia y
   exigen aprobación (E0-08). Repetible: no toca parámetros ni valores existentes. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57964, 'Confirme la base destino del horario de caja.', 1;

BEGIN TRANSACTION;
INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
SELECT s.Clave, 'Caja', s.Descripcion, s.TipoDato, 1, 1
FROM (VALUES
    ('FUNCION_CAJA_HORARIO', N'Exigir el horario de atención al abrir la caja', 'Booleano'),
    ('CAJ_HORARIO_LUNES', N'Horario de caja del lunes: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_MARTES', N'Horario de caja del martes: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_MIERCOLES', N'Horario de caja del miércoles: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_JUEVES', N'Horario de caja del jueves: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_VIERNES', N'Horario de caja del viernes: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_SABADO', N'Horario de caja del sábado: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_DOMINGO', N'Horario de caja del domingo: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_FERIADO', N'Horario de caja en feriado: CERRADO o HH:MM-HH:MM[,HH:MM-HH:MM]', 'Texto'),
    ('CAJ_HORARIO_EXCEPCIONES', N'Horarios de caja por fecha: "AAAA-MM-DD CERRADO" o "AAAA-MM-DD HH:MM-HH:MM"', 'Lista')
) AS s (Clave, Descripcion, TipoDato)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = s.Clave);
INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, 'false', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave = 'FUNCION_CAJA_HORARIO'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);
COMMIT;
