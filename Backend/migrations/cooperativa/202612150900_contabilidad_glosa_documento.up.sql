/* #456 · Glosa por línea y documento de soporte del asiento manual.
   - Contabilidad.AsientoManualLinea.Glosa y Contabilidad.MovimientosContables.Glosa,
     nvarchar(200) NULL: la glosa se escribe en el borrador y pasa al movimiento cuando el
     asiento se contabiliza. Las filas existentes y los asientos automáticos quedan en NULL.
   - Contabilidad.AsientoDocumentoSoporte: tipo y número del documento (factura, acta...),
     uno por asiento. Va en tabla propia para no tocar AsientoContable ni sus triggers.
   Agregar columnas NULL sin DEFAULT no reescribe la tabla de movimientos.
   Aplicarla ANTES de publicar el código de #456: la API lee estos objetos.
   Idempotente: se puede volver a correr. Revertir: .down.sql (se pierden las glosas y los
   documentos guardados). */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57456, 'Confirme la base destino (glosa y documento de soporte #456).', 1;
IF OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoManualLinea', N'U') IS NULL
    THROW 57456, 'Faltan las tablas de asientos (E4-04).', 1;

BEGIN TRANSACTION;

IF COL_LENGTH('Contabilidad.AsientoManualLinea', 'Glosa') IS NULL
    ALTER TABLE Contabilidad.AsientoManualLinea ADD Glosa nvarchar(200) NULL;
IF COL_LENGTH('Contabilidad.MovimientosContables', 'Glosa') IS NULL
    ALTER TABLE Contabilidad.MovimientosContables ADD Glosa nvarchar(200) NULL;

IF OBJECT_ID(N'Contabilidad.AsientoDocumentoSoporte', N'U') IS NULL
    CREATE TABLE Contabilidad.AsientoDocumentoSoporte (
        IdAsientoContable int NOT NULL
            CONSTRAINT PK_AsientoDocumentoSoporte PRIMARY KEY
            CONSTRAINT FK_AsientoDocumentoSoporte_Asiento
            REFERENCES Contabilidad.AsientoContable (IdAsientoContable),
        TipoDocumento nvarchar(40) NOT NULL
            CONSTRAINT CK_AsientoDocumentoSoporte_Tipo CHECK (LEN(TipoDocumento) > 0),
        NumeroDocumento nvarchar(60) NOT NULL
            CONSTRAINT CK_AsientoDocumentoSoporte_Numero CHECK (LEN(NumeroDocumento) > 0)
    );

-- Un objeto previo con el mismo nombre y otra forma no se da por bueno (nvarchar: 2 bytes)
IF EXISTS (
    SELECT 1
    FROM (VALUES
        (N'Contabilidad.AsientoManualLinea', N'Glosa', 400, 1),
        (N'Contabilidad.MovimientosContables', N'Glosa', 400, 1),
        (N'Contabilidad.AsientoDocumentoSoporte', N'TipoDocumento', 80, 0),
        (N'Contabilidad.AsientoDocumentoSoporte', N'NumeroDocumento', 120, 0)
    ) AS e (Tabla, Columna, Bytes, AdmiteNulo)
    WHERE NOT EXISTS (
        SELECT 1 FROM sys.columns AS c
        WHERE c.object_id = OBJECT_ID(e.Tabla, N'U')
          AND c.column_id = COLUMNPROPERTY(OBJECT_ID(e.Tabla, N'U'), e.Columna, 'ColumnId')
          AND c.user_type_id = TYPE_ID(N'nvarchar')
          AND c.max_length = e.Bytes AND c.is_nullable = e.AdmiteNulo
    )
)
    THROW 57456, 'La glosa o el documento de soporte existen con otra definicion.', 1;

COMMIT TRANSACTION;
