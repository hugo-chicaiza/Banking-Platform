-- multientidad: una-vez
/* GOB-I02 · Retira las tablas solo si están vacías. Los motivos oficiales se conservan: son un
   catálogo común que otros módulos pueden usar. Antes corra el .down de los valores. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I02.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Seguridad.CodigoVerificacion', N'U') IS NOT NULL
BEGIN
    -- Sin la política se ven las filas de todas las entidades
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
        DROP FILTER PREDICATE ON Seguridad.CodigoVerificacion,
        DROP BLOCK PREDICATE ON Seguridad.CodigoVerificacion;');
    IF EXISTS (SELECT 1 FROM Seguridad.CodigoVerificacion WITH (TABLOCKX, HOLDLOCK))
        THROW 57994, N'Seguridad.CodigoVerificacion tiene registros y debe conservarse.', 1;
    DROP TABLE Seguridad.CodigoVerificacion;
END;
IF OBJECT_ID(N'Cuentas.CertificadoMovimiento', N'U') IS NOT NULL
BEGIN
    -- Sin la política se ven las filas de todas las entidades
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        DROP FILTER PREDICATE ON Cuentas.CertificadoMovimiento,
        DROP BLOCK PREDICATE ON Cuentas.CertificadoMovimiento;');
    IF EXISTS (SELECT 1 FROM Cuentas.CertificadoMovimiento WITH (TABLOCKX, HOLDLOCK))
        THROW 57994, N'Cuentas.CertificadoMovimiento tiene registros y debe conservarse.', 1;
    DROP TABLE Cuentas.CertificadoMovimiento;
END;
IF OBJECT_ID(N'Cuentas.CertificadoAportacion', N'U') IS NOT NULL
BEGIN
    -- Sin la política se ven las filas de todas las entidades
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        DROP FILTER PREDICATE ON Cuentas.CertificadoAportacion,
        DROP BLOCK PREDICATE ON Cuentas.CertificadoAportacion;');
    IF EXISTS (SELECT 1 FROM Cuentas.CertificadoAportacion WITH (TABLOCKX, HOLDLOCK))
        THROW 57994, N'Cuentas.CertificadoAportacion tiene registros y debe conservarse.', 1;
    DROP TABLE Cuentas.CertificadoAportacion;
END;
DELETE FROM Parametros.Parametro
WHERE Clave IN ('CTA_CAPITAL_SOCIAL_MINIMO', 'CTA_CAPITAL_MINIMO_EXENTO');
UPDATE Parametros.Parametro SET ValorMaximo = 100
WHERE Clave = 'CTA_APORTE_TOPE_PORCENTAJE' AND ValorMaximo = 5;
COMMIT TRANSACTION;
