/* E7-01 (#401) · Reversión de 202612091900_e7401_textos_tipo_transaccion.

   Devuelve Desembolso_Credito.Descripcion a sus bytes anteriores ('Acreditación del crédito en
   la cuenta del socio'). Solo actúa si el valor actual es el nuevo o ya es el anterior;
   cualquier otro detiene la reversión (57478). Sin el tipo, no hace nada. No toca otras
   columnas, filas ni permisos de canal. Idempotente. */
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

IF EXISTS (SELECT 1 FROM @Cambios
           WHERE CONVERT(varbinary(400), CONVERT(varchar(400), Nuevo)) <> NuevoBytes)
    THROW 57477, N'El mapeo no llegó íntegro (revise la codificación del script).', 1;

BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM @Cambios c
           JOIN Transacciones.TipoTransaccion t WITH (UPDLOCK, HOLDLOCK) ON t.CodigoTipo = c.CodigoTipo
           WHERE COALESCE(CONVERT(varbinary(250), CASE c.Columna WHEN N'Nombre' THEN t.Nombre ELSE t.Descripcion END), 0x)
                 NOT IN (c.Anterior, c.NuevoBytes))
    THROW 57478, N'Un texto actual no es el de la migración; no se revierte sobre un valor desconocido.', 1;

UPDATE t SET Nombre = CONVERT(varchar(250), c.Anterior)
FROM Transacciones.TipoTransaccion t
JOIN @Cambios c ON c.CodigoTipo = t.CodigoTipo AND c.Columna = N'Nombre'
WHERE CONVERT(varbinary(250), t.Nombre) <> c.Anterior;

UPDATE t SET Descripcion = CONVERT(varchar(250), c.Anterior)
FROM Transacciones.TipoTransaccion t
JOIN @Cambios c ON c.CodigoTipo = t.CodigoTipo AND c.Columna = N'Descripcion'
WHERE CONVERT(varbinary(250), t.Descripcion) <> c.Anterior;

IF EXISTS (SELECT 1 FROM @Cambios c JOIN Transacciones.TipoTransaccion t ON t.CodigoTipo = c.CodigoTipo
           WHERE CONVERT(varbinary(250), CASE c.Columna WHEN N'Nombre' THEN t.Nombre ELSE t.Descripcion END) <> c.Anterior)
    THROW 57479, N'La reversión no restauró algún texto.', 1;
COMMIT;
