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
    IF EXISTS (
        SELECT 1 FROM (VALUES (OBJECT_ID('Organizacion.Usuarios')),
                              (OBJECT_ID('Seguridad.SesionPersonal')),
                              (OBJECT_ID('Seguridad.SolicitudAprobacion')),
                              (OBJECT_ID('Seguridad.AprobacionAplicada'))) t(id)
        WHERE NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=t.id AND name='IdEntidad')
           OR (SELECT COUNT(DISTINCT r.predicate_type_desc)
               FROM sys.security_predicates r JOIN sys.security_policies p ON p.object_id=r.object_id
               WHERE r.target_object_id=t.id AND p.is_enabled=1
                 AND r.predicate_type_desc IN ('FILTER','BLOCK')
                 AND r.predicate_definition LIKE '%IdEntidad%')<>2)
        THROW 57953, 'Revise el aislamiento de SeguridadDB.', 1;

    DECLARE @presentes int, @validas int;
    SELECT @presentes=COUNT(c.column_id),
           @validas=SUM(CASE WHEN TYPE_NAME(c.user_type_id)=v.tipo AND c.max_length=v.bytes
                          AND c.is_nullable=1 AND c.is_computed=0 AND c.default_object_id=0
                          AND (v.tipo<>'datetime2' OR c.scale=7) THEN 1 ELSE 0 END)
    FROM (VALUES ('Organizacion.Usuarios','SolicitudMfa','bigint',8),
                 ('Organizacion.Usuarios','ControlesMfa','nvarchar',1000),
                 ('Organizacion.Usuarios','ExcepcionMfaDesdeUTC','datetime2',8),
                 ('Organizacion.Usuarios','ExcepcionMfaHasta','datetime2',8),
                 ('Seguridad.SesionPersonal','SolicitudMfa','bigint',8)) v(tabla,columna,tipo,bytes)
    LEFT JOIN sys.columns c ON c.object_id=OBJECT_ID(v.tabla) AND c.name=v.columna;

    IF @presentes<>0 AND @validas<>5
        THROW 57954, 'Esquema MFA parcial o incompatible.', 1;

    IF @presentes=0
    BEGIN
        ALTER TABLE Organizacion.Usuarios ADD SolicitudMfa bigint NULL, ControlesMfa nvarchar(500) NULL,
            ExcepcionMfaDesdeUTC datetime2(7) NULL, ExcepcionMfaHasta datetime2(7) NULL;
        ALTER TABLE Seguridad.SesionPersonal ADD SolicitudMfa bigint NULL;
    END;

    IF OBJECT_ID('Organizacion.CK_SEG_I04_Mfa','C') IS NULL
    BEGIN
        EXEC(N'ALTER TABLE Organizacion.Usuarios WITH CHECK ADD CONSTRAINT CK_SEG_I04_Mfa CHECK (
            (SolicitudMfa IS NULL AND ControlesMfa IS NULL AND ExcepcionMfaDesdeUTC IS NULL AND ExcepcionMfaHasta IS NULL)
            OR (SolicitudMfa IS NOT NULL AND ControlesMfa IS NOT NULL AND LEN(ControlesMfa)>=20
                AND ExcepcionMfaDesdeUTC IS NOT NULL AND ExcepcionMfaHasta IS NOT NULL
                AND ExcepcionMfaHasta>ExcepcionMfaDesdeUTC
                AND ExcepcionMfaHasta<=DATEADD(hour,24,ExcepcionMfaDesdeUTC)))');
        EXEC(N'ALTER TABLE Organizacion.Usuarios WITH CHECK ADD CONSTRAINT FK_Usuarios_Mfa
              FOREIGN KEY(IdEntidad,SolicitudMfa) REFERENCES Seguridad.SolicitudAprobacion(IdEntidad,IdSolicitud)');
        EXEC(N'ALTER TABLE Seguridad.SesionPersonal WITH CHECK ADD CONSTRAINT FK_SesionPersonal_Mfa
              FOREIGN KEY(IdEntidad,SolicitudMfa) REFERENCES Seguridad.SolicitudAprobacion(IdEntidad,IdSolicitud)');
        -- Solo revertir lo creado en esta instalacion.
        DECLARE @origen int=CASE WHEN @presentes=0 THEN 1 ELSE 0 END + CASE WHEN @existe=0 THEN 2 ELSE 0 END;
        EXEC sys.sp_addextendedproperty @name=N'SEG_I04_202612301904',@value=@origen,
            @level0type=N'SCHEMA',@level0name=N'Organizacion',@level1type=N'TABLE',@level1name=N'Usuarios',
            @level2type=N'CONSTRAINT',@level2name=N'CK_SEG_I04_Mfa';
    END;

    IF NOT EXISTS (SELECT 1 FROM sys.check_constraints c JOIN sys.extended_properties e
                   ON e.class=1 AND e.major_id=c.object_id AND e.name='SEG_I04_202612301904'
                   WHERE c.parent_object_id=OBJECT_ID('Organizacion.Usuarios') AND c.name='CK_SEG_I04_Mfa'
                     AND c.is_disabled=0 AND c.is_not_trusted=0)
       OR (SELECT COUNT(*) FROM sys.foreign_keys WHERE object_id IN
           (OBJECT_ID('Organizacion.FK_Usuarios_Mfa'),OBJECT_ID('Seguridad.FK_SesionPersonal_Mfa'))
           AND referenced_object_id=OBJECT_ID('Seguridad.SolicitudAprobacion')
           AND is_disabled=0 AND is_not_trusted=0)<>2
        THROW 57955, 'Revise las restricciones MFA.', 1;

    IF @existe=0
        INSERT Seguridad.TransaccionesInterfaz
            (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
        VALUES (@codigo,N'Excepcion temporal de passkey','Seguridad','seguridad',N'["ADMIN"]','seg:mfa:aprobar',1,'A');
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
