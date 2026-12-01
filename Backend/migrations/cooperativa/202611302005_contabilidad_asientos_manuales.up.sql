/* E4-04 (#383) · Asientos manuales.
   La cabecera vive en Contabilidad.AsientoContable desde el borrador (BORRADOR, totales
   0/0) con un NumeroAsiento provisional 'B' + Contabilidad.SeqBorradorAsiento: nunca
   coincide con el patrón YYYYMMDD-AAA-000000 de usp_GenerarNumeroAsiento y cabe en
   varchar(20) ('B' + 19 dígitos). Las líneas editables del borrador quedan en
   Contabilidad.AsientoManualLinea hasta que se aprueba; el motivo de la anulación de un
   borrador, en Contabilidad.AsientoManualAnulacion. Idempotente: se puede volver a correr. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57840, 'Confirme la base destino (asientos manuales E4-04).', 1;
IF OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.TiposAsiento', N'U') IS NULL
    THROW 57840, 'Faltan las tablas contables base.', 1;

BEGIN TRANSACTION;

-- Tipo de asiento manual (EsManual = 1). develop no siembra ninguno; #373 permitirá
-- renombrarlo o desactivarlo, no crearlo.
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK, HOLDLOCK)
               WHERE Codigo = 'ASIENTO_MANUAL')
BEGIN
    INSERT Contabilidad.TiposAsiento (Codigo, Nombre, Descripcion, EsManual, Estado)
    VALUES ('ASIENTO_MANUAL', N'Asiento manual', N'Asiento manual con aprobación (E4-04)', 1, 'A');
    DECLARE @tipo int = CONVERT(int, SCOPE_IDENTITY());
    EXEC sys.sp_addextendedproperty @name = N'E404_TipoAsientoManual', @value = @tipo;
END;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento
               WHERE Codigo = 'ASIENTO_MANUAL' AND EsManual = 1)
    THROW 57840, 'El tipo ASIENTO_MANUAL existe con otra definicion. No se sobrescribe.', 1;

IF OBJECT_ID(N'Contabilidad.SeqBorradorAsiento', N'SO') IS NULL
    CREATE SEQUENCE Contabilidad.SeqBorradorAsiento
        AS bigint START WITH 1 INCREMENT BY 1 MINVALUE 1 NO CYCLE;

IF OBJECT_ID(N'Contabilidad.AsientoManualLinea', N'U') IS NULL
    CREATE TABLE Contabilidad.AsientoManualLinea (
        IdAsientoManualLinea int IDENTITY(1, 1) NOT NULL
            CONSTRAINT PK_AsientoManualLinea PRIMARY KEY,
        IdAsientoContable int NOT NULL
            CONSTRAINT FK_AsientoManualLinea_Asiento
            REFERENCES Contabilidad.AsientoContable (IdAsientoContable),
        Orden smallint NOT NULL
            CONSTRAINT CK_AsientoManualLinea_Orden CHECK (Orden >= 1),
        IdCuentaContable int NOT NULL
            CONSTRAINT FK_AsientoManualLinea_Cuenta
            REFERENCES Contabilidad.CuentasContables (IdCuentaContable),
        TipoMovimiento varchar(7) NOT NULL
            CONSTRAINT CK_AsientoManualLinea_Tipo CHECK (TipoMovimiento IN ('DEBITO', 'CREDITO')),
        Monto decimal(18, 2) NOT NULL
            CONSTRAINT CK_AsientoManualLinea_Monto CHECK (Monto > 0),
        CONSTRAINT UQ_AsientoManualLinea_Orden UNIQUE (IdAsientoContable, Orden)
    );

IF OBJECT_ID(N'Contabilidad.AsientoManualAnulacion', N'U') IS NULL
    CREATE TABLE Contabilidad.AsientoManualAnulacion (
        IdAsientoContable int NOT NULL
            CONSTRAINT PK_AsientoManualAnulacion PRIMARY KEY
            CONSTRAINT FK_AsientoManualAnulacion_Asiento
            REFERENCES Contabilidad.AsientoContable (IdAsientoContable),
        Motivo nvarchar(300) NOT NULL
            CONSTRAINT CK_AsientoManualAnulacion_Motivo CHECK (LEN(Motivo) > 0),
        AnuladoPor int NOT NULL,
        FechaAnulacion datetime2(7) NOT NULL
            CONSTRAINT DF_AsientoManualAnulacion_Fecha DEFAULT (SYSUTCDATETIME())
    );

COMMIT TRANSACTION;
