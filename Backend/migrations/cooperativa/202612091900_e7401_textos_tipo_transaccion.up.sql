/* E7-01 (#401) · Textos de Transacciones.TipoTransaccion sin "socio".

   El diagnóstico de solo lectura en Azure (2026-12-09) encontró una sola celda con la palabra:
   Desembolso_Credito.Descripcion = 'Acreditación del crédito en la cuenta del socio'
   (varchar(250), SQL_Latin1_General_CP1_CI_AS, 0 transacciones históricas).
   Pasa a 'Acreditación del crédito en la cuenta del cliente'.

   Solo cambia esa Descripcion. No toca CodigoTipo, Nombre, Naturaleza, AfectaSaldo, Estado,
   TipoTransaccionCanal (permisos de canal, incluido SIS) ni relaciones: todas usan CodigoTipo,
   y ni el backend ni usp_AutorizarOperacion leen Nombre o Descripcion de esta tabla.

   Protecciones:
   - 57476: falta SESSION_CONTEXT('migration_database') = DB_NAME().
   - 57477: el texto nuevo no es válido: contiene "socio", no cabe, no se representa en la
     página de códigos de la columna o sus bytes no son NuevoBytes (p. ej. el script se abrió con
     otra codificación y las tildes llegaron alteradas).
   - 57478: el texto actual no es el anterior (fijado por sus bytes) ni el nuevo: no se aplica
     sobre un valor desconocido.
   - 57479: tras el cambio quedaría la palabra "socio(s)/socia(s)" o el cambio no quedó aplicado.
   Si el tipo no existe (bases sin el catálogo heredado, como el laboratorio), no hay texto que
   corregir y no hace nada. Idempotente: aplicada, no cambia nada. Reversión: .down.sql
   restaura los bytes anteriores. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57476, N'Confirme la base destino de los textos de TipoTransaccion (E7-01).', 1;

DECLARE @Cambios TABLE (
    CodigoTipo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    Columna sysname NOT NULL CHECK (Columna IN (N'Nombre', N'Descripcion')),
    Anterior varbinary(250) NOT NULL,
    Nuevo nvarchar(400) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    NuevoBytes varbinary(250) NOT NULL,
    PRIMARY KEY (CodigoTipo, Columna)
);
INSERT @Cambios (CodigoTipo, Columna, Anterior, Nuevo, NuevoBytes) VALUES
    -- Desembolso_Credito.Descripcion: 'Acreditación del crédito en la cuenta del socio' (diagnóstico de Azure, 2026-12-09)
    ('Desembolso_Credito', N'Descripcion', 0x41637265646974616369F36E2064656C206372E96469746F20656E206C61206375656E74612064656C20736F63696F,
     N'Acreditación del crédito en la cuenta del cliente',
     0x41637265646974616369F36E2064656C206372E96469746F20656E206C61206375656E74612064656C20636C69656E7465);

DECLARE @Actual TABLE (CodigoTipo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL, Columna sysname NOT NULL, Valor varbinary(250) NULL,
                       PRIMARY KEY (CodigoTipo, Columna));

IF EXISTS (SELECT 1 FROM @Cambios
           WHERE Nuevo LIKE N'%socio%'
              OR DATALENGTH(CONVERT(varchar(400), Nuevo)) > COL_LENGTH(N'Transacciones.TipoTransaccion', Columna)
              OR CONVERT(nvarchar(400), CONVERT(varchar(400), Nuevo)) <> Nuevo COLLATE Latin1_General_100_BIN2
              OR CONVERT(varbinary(400), CONVERT(varchar(400), Nuevo)) <> NuevoBytes)
    THROW 57477, N'Un texto nuevo no es válido para la columna.', 1;

BEGIN TRANSACTION;
INSERT @Actual (CodigoTipo, Columna, Valor)
SELECT c.CodigoTipo, c.Columna,
       CONVERT(varbinary(250), CASE c.Columna WHEN N'Nombre' THEN t.Nombre ELSE t.Descripcion END)
FROM @Cambios c
JOIN Transacciones.TipoTransaccion t WITH (UPDLOCK, HOLDLOCK) ON t.CodigoTipo = c.CodigoTipo;

-- Un tipo que no existe no tiene texto que corregir.
DELETE c FROM @Cambios c
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion t WHERE t.CodigoTipo = c.CodigoTipo);

IF EXISTS (SELECT 1 FROM @Cambios c JOIN @Actual a ON a.CodigoTipo = c.CodigoTipo AND a.Columna = c.Columna
           WHERE a.Valor IS NULL
              OR (a.Valor <> c.Anterior AND a.Valor <> c.NuevoBytes))
    THROW 57478, N'Un texto actual no coincide con el diagnosticado; no se aplica sobre un valor desconocido.', 1;

UPDATE t SET Nombre = CONVERT(varchar(250), c.Nuevo)
FROM Transacciones.TipoTransaccion t
JOIN @Cambios c ON c.CodigoTipo = t.CodigoTipo AND c.Columna = N'Nombre'
WHERE CONVERT(varbinary(250), t.Nombre) = c.Anterior;

UPDATE t SET Descripcion = CONVERT(varchar(250), c.Nuevo)
FROM Transacciones.TipoTransaccion t
JOIN @Cambios c ON c.CodigoTipo = t.CodigoTipo AND c.Columna = N'Descripcion'
WHERE CONVERT(varbinary(250), t.Descripcion) = c.Anterior;

IF EXISTS (SELECT 1 FROM @Cambios c JOIN Transacciones.TipoTransaccion t ON t.CodigoTipo = c.CodigoTipo
           WHERE CONVERT(varbinary(250), CASE c.Columna WHEN N'Nombre' THEN t.Nombre ELSE t.Descripcion END)
                 <> c.NuevoBytes)
   OR EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
              WHERE ' ' + LOWER(CONCAT(Nombre, ' ', Descripcion)) + ' ' LIKE '%[^a-z]socio[^a-z]%'
                 OR ' ' + LOWER(CONCAT(Nombre, ' ', Descripcion)) + ' ' LIKE '%[^a-z]socios[^a-z]%'
                 OR ' ' + LOWER(CONCAT(Nombre, ' ', Descripcion)) + ' ' LIKE '%[^a-z]socia[^a-z]%'
                 OR ' ' + LOWER(CONCAT(Nombre, ' ', Descripcion)) + ' ' LIKE '%[^a-z]socias[^a-z]%')
    THROW 57479, N'Quedan textos con "socio" o un cambio no quedó aplicado.', 1;
COMMIT;
