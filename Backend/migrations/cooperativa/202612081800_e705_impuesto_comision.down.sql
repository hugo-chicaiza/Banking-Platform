/* Retira el impuesto de comisiones. Se niega si ya se configuró o se aplicó. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57965, 'Confirme la base destino del impuesto de comisiones.', 1;

BEGIN TRANSACTION;
/* Por la FK de TransaccionComision, sin tratamientos tampoco hay cobros con impuesto. */
IF OBJECT_ID(N'Transacciones.ComisionImpuesto', N'U') IS NOT NULL
    EXEC(N'IF EXISTS (SELECT 1 FROM Transacciones.ComisionImpuesto WITH (TABLOCKX, HOLDLOCK))
        THROW 57965, ''Hay tratamientos tributarios registrados; no se retira.'', 1;');
IF EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
           JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
           WHERE p.Clave = 'TRX_IMPUESTO_COMISION_PORCENTAJE'
              OR (p.Clave = 'FUNCION_COMISION_IMPUESTO'
                  AND NOT (v.Valor = 'false' AND v.CreadoPor IS NULL AND v.IdSolicitud IS NULL)))
    THROW 57965, 'El impuesto de comisiones ya tiene configuración; no se retira.', 1;
IF COL_LENGTH(N'Transacciones.TransaccionComision', N'IdComisionImpuesto') IS NOT NULL
BEGIN
    ALTER TABLE Transacciones.TransaccionComision DROP CONSTRAINT IF EXISTS
        CK_TransaccionComision_Impuesto, FK_TransaccionComision_Impuesto,
        FK_TransaccionComision_ParametroImpuesto;
    ALTER TABLE Transacciones.TransaccionComision DROP COLUMN
        IdComisionImpuesto, BaseImponible, PorcentajeImpuesto, IdParametroImpuesto, MontoImpuesto;
END;
DROP TABLE IF EXISTS Transacciones.ComisionImpuesto;
DELETE v FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
WHERE p.Clave = 'FUNCION_COMISION_IMPUESTO';
DELETE Parametros.Parametro
WHERE Clave IN ('FUNCION_COMISION_IMPUESTO', 'TRX_IMPUESTO_COMISION_PORCENTAJE');
COMMIT;
