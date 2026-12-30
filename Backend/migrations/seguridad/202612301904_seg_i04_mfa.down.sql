-- multientidad: una-vez
-- #1068 / 1.7.0 / 202612281004
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF ISNULL(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
   OR OBJECT_ID(N'Organizacion.Usuarios',N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.SesionPersonal',N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.TransaccionesInterfaz',N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.SolicitudAprobacion',N'U') IS NULL
   OR OBJECT_ID(N'Seguridad.AprobacionAplicada',N'U') IS NULL
    THROW 57951, 'Confirme SeguridadDB y las dependencias de E0-08 y SEG-I04.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @codigo varchar(20)='SEG-MFA-EXCEPCION', @existe bit=0;
    IF EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK,HOLDLOCK)
               WHERE CodigoTransaccion=@codigo)
        SET @existe=1;
    IF @existe=1 AND NOT EXISTS (
        SELECT 1 FROM Seguridad.TransaccionesInterfaz
        WHERE CodigoTransaccion=@codigo AND Modulo='Seguridad' AND BaseObjetivo='seguridad'
          AND RolesEjecucion COLLATE Latin1_General_100_BIN2=N'["ADMIN"]'
          AND PermisoAprobacion COLLATE Latin1_General_100_BIN2='seg:mfa:aprobar'
          AND EsSensible=1 AND Estado='A')
        THROW 57952, 'Registro incompatible con SEG-I04.', 1;
    DECLARE @origen int=(SELECT TRY_CONVERT(int,value) FROM sys.extended_properties
        WHERE class=1 AND major_id=OBJECT_ID('Organizacion.CK_SEG_I04_Mfa','C')
          AND minor_id=0 AND name='SEG_I04_202612301904');
    IF @origen IS NULL AND OBJECT_ID('Organizacion.CK_SEG_I04_Mfa','C') IS NULL
    BEGIN
        COMMIT TRANSACTION;
        RETURN;
    END;
    IF ISNULL(@origen,-1) NOT BETWEEN 0 AND 3
        THROW 57956, 'No se pudo identificar el origen del cambio.', 1;

    -- Validacion del motor sobre toda la tabla, incluso filas invisibles por RLS.
    -- Los bloqueos de esquema se mantienen hasta el COMMIT.
    IF @origen<>0
    BEGIN
        ALTER TABLE Seguridad.SolicitudAprobacion WITH CHECK ADD CONSTRAINT CK_I04_SinSolicitudes
            CHECK (CodigoTransaccion<>'SEG-MFA-EXCEPCION');
        ALTER TABLE Seguridad.AprobacionAplicada WITH CHECK ADD CONSTRAINT CK_I04_SinAplicaciones
            CHECK (CodigoTransaccion<>'SEG-MFA-EXCEPCION');
    END;
    IF @origen & 1=1
    BEGIN
        EXEC(N'ALTER TABLE Organizacion.Usuarios WITH CHECK ADD CONSTRAINT CK_I04_SinUsuarios
              CHECK (SolicitudMfa IS NULL AND ControlesMfa IS NULL AND ExcepcionMfaDesdeUTC IS NULL AND ExcepcionMfaHasta IS NULL)');
        EXEC(N'ALTER TABLE Seguridad.SesionPersonal WITH CHECK ADD CONSTRAINT CK_I04_SinSesiones CHECK (SolicitudMfa IS NULL)');
    END;
    IF @origen & 2=2
        DELETE Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion=@codigo;

    ALTER TABLE Seguridad.SesionPersonal DROP CONSTRAINT FK_SesionPersonal_Mfa;
    ALTER TABLE Organizacion.Usuarios DROP CONSTRAINT FK_Usuarios_Mfa, CK_SEG_I04_Mfa;
    IF @origen & 1=1
    BEGIN
        ALTER TABLE Seguridad.SesionPersonal DROP CONSTRAINT CK_I04_SinSesiones;
        ALTER TABLE Organizacion.Usuarios DROP CONSTRAINT CK_I04_SinUsuarios;
        ALTER TABLE Seguridad.SesionPersonal DROP COLUMN SolicitudMfa;
        ALTER TABLE Organizacion.Usuarios DROP COLUMN SolicitudMfa,ControlesMfa,ExcepcionMfaDesdeUTC,ExcepcionMfaHasta;
    END;
    IF @origen<>0
    BEGIN
        ALTER TABLE Seguridad.AprobacionAplicada DROP CONSTRAINT CK_I04_SinAplicaciones;
        ALTER TABLE Seguridad.SolicitudAprobacion DROP CONSTRAINT CK_I04_SinSolicitudes;
    END;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
