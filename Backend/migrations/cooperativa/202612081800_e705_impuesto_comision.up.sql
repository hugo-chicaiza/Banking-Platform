/* E7-05 (D-18) · Impuesto de las comisiones: estructura, sin tratamientos ni porcentajes.
   FUNCION_COMISION_IMPUESTO nace en 'false': aplicar esta migración no cambia ningún cobro.
   La cuenta contable del impuesto va en una versión de la plantilla CUENTAS_COMISION (E4-03).
   Repetible. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57965, 'Confirme la base destino del impuesto de comisiones.', 1;
IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdTransaccionCobro') IS NULL
    THROW 57965, 'Falta 202612011450_e705_trazabilidad_comision.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.ComisionImpuesto', N'U') IS NULL
    CREATE TABLE Transacciones.ComisionImpuesto (
        IdComisionImpuesto int IDENTITY NOT NULL CONSTRAINT PK_ComisionImpuesto PRIMARY KEY,
        IdComision int NOT NULL
            CONSTRAINT FK_ComisionImpuesto_Comision REFERENCES Transacciones.Comisiones (IdComision),
        Tratamiento varchar(10) NOT NULL
            CONSTRAINT CK_ComisionImpuesto_Tratamiento CHECK (Tratamiento IN ('GRAVADA','EXENTA','NO_SUJETA')),
        TarifaIncluyeImpuesto bit NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NULL,
        IdSolicitud bigint NOT NULL CONSTRAINT UQ_ComisionImpuesto_Solicitud UNIQUE,
        FechaRegistro datetime2(7) NOT NULL CONSTRAINT DF_ComisionImpuesto_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT UQ_ComisionImpuesto_Inicio UNIQUE (IdComision, VigenciaDesde),
        CONSTRAINT UQ_ComisionImpuesto_Comision UNIQUE (IdComisionImpuesto, IdComision),
        CONSTRAINT CK_ComisionImpuesto_Vigencia CHECK (VigenciaHasta IS NULL OR VigenciaHasta > VigenciaDesde),
        CONSTRAINT CK_ComisionImpuesto_Tarifa CHECK (
            (Tratamiento = 'GRAVADA' AND TarifaIncluyeImpuesto IS NOT NULL)
            OR (Tratamiento <> 'GRAVADA' AND TarifaIncluyeImpuesto IS NULL))
    );

EXEC(N'CREATE OR ALTER TRIGGER Transacciones.trg_ComisionImpuesto_Versiones
ON Transacciones.ComisionImpuesto AFTER INSERT, UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    /* Una versión solo se cierra; no se edita ni se borra. */
    IF EXISTS (
        SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.IdComisionImpuesto = d.IdComisionImpuesto
        WHERE i.IdComisionImpuesto IS NULL OR d.VigenciaHasta IS NOT NULL
           OR i.IdComision <> d.IdComision OR i.Tratamiento <> d.Tratamiento
           OR ISNULL(i.TarifaIncluyeImpuesto, 0) <> ISNULL(d.TarifaIncluyeImpuesto, 0)
           OR i.VigenciaDesde <> d.VigenciaDesde OR i.IdSolicitud <> d.IdSolicitud)
        THROW 57966, N''El tratamiento tributario es inmutable; registre una versión nueva.'', 1;
    IF EXISTS (
        SELECT 1 FROM inserted i
        JOIN Transacciones.ComisionImpuesto o WITH (UPDLOCK, HOLDLOCK)
          ON o.IdComision = i.IdComision AND o.IdComisionImpuesto <> i.IdComisionImpuesto
        WHERE (o.VigenciaHasta IS NULL OR o.VigenciaHasta > i.VigenciaDesde)
          AND (i.VigenciaHasta IS NULL OR i.VigenciaHasta > o.VigenciaDesde))
        THROW 57966, N''El tratamiento tributario se solapa con otro de la misma comisión.'', 1;
END');

IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdComisionImpuesto') IS NULL
    ALTER TABLE Transacciones.TransaccionComision ADD
        IdComisionImpuesto int NULL,
        BaseImponible decimal(18,2) NULL,
        PorcentajeImpuesto decimal(9,4) NULL,
        IdParametroImpuesto int NULL
            CONSTRAINT FK_TransaccionComision_ParametroImpuesto
            REFERENCES Parametros.ParametroValor (IdParametroValor),
        MontoImpuesto decimal(18,2) NULL;
IF OBJECT_ID(N'Transacciones.FK_TransaccionComision_Impuesto', N'F') IS NULL
    EXEC(N'ALTER TABLE Transacciones.TransaccionComision ADD CONSTRAINT FK_TransaccionComision_Impuesto
        FOREIGN KEY (IdComisionImpuesto, IdComision)
        REFERENCES Transacciones.ComisionImpuesto (IdComisionImpuesto, IdComision)');
/* MontoAplicado es el total debitado: base más impuesto. */
IF OBJECT_ID(N'Transacciones.CK_TransaccionComision_Impuesto', N'C') IS NULL
    EXEC(N'ALTER TABLE Transacciones.TransaccionComision ADD CONSTRAINT CK_TransaccionComision_Impuesto CHECK (
        (IdComisionImpuesto IS NULL AND BaseImponible IS NULL AND PorcentajeImpuesto IS NULL
            AND IdParametroImpuesto IS NULL AND MontoImpuesto IS NULL)
        OR (IdComisionImpuesto IS NOT NULL AND BaseImponible IS NOT NULL AND MontoImpuesto IS NOT NULL
            AND BaseImponible > 0 AND MontoImpuesto >= 0 AND BaseImponible + MontoImpuesto = MontoAplicado
            AND ((PorcentajeImpuesto IS NULL AND IdParametroImpuesto IS NULL AND MontoImpuesto = 0)
              OR (PorcentajeImpuesto IS NOT NULL AND IdParametroImpuesto IS NOT NULL))))');

INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible, AdmiteAgencia)
SELECT s.Clave, 'Transacciones', s.Descripcion, s.TipoDato, s.Unidad, s.Minimo, s.Maximo, 1, 0
FROM (VALUES
    ('FUNCION_COMISION_IMPUESTO', N'Aplicar el impuesto a las comisiones gravadas (D-18)', 'Booleano', NULL, NULL, NULL),
    ('TRX_IMPUESTO_COMISION_PORCENTAJE', N'Porcentaje del impuesto de las comisiones gravadas', 'Decimal', 'Porcentaje', 0, 100)
) AS s (Clave, Descripcion, TipoDato, Unidad, Minimo, Maximo)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK) WHERE p.Clave = s.Clave);
INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, 'false', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave = 'FUNCION_COMISION_IMPUESTO'
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);
COMMIT;
