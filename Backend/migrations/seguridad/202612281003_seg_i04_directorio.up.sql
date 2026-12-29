-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Confirme SeguridadDB.',1;
BEGIN TRANSACTION;


IF OBJECT_ID(N'Seguridad.DirectorioPersonal',N'U') IS NULL
BEGIN
 CREATE TABLE Seguridad.DirectorioPersonal(
 IdEntidad smallint NOT NULL CONSTRAINT DF_DirectorioPersonal_IdEntidad DEFAULT(CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
 IdSolicitud bigint NOT NULL, UsuarioID int NULL, AplicadoUTC datetime2 NULL,
 PRIMARY KEY(IdEntidad,IdSolicitud));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Propia',
 @level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'DirectorioPersonal';
END;
IF OBJECT_ID(N'Aislamiento.fn_Filtro') IS NOT NULL AND NOT EXISTS
 (SELECT 1 FROM sys.security_predicates WHERE target_object_id=OBJECT_ID('Seguridad.DirectorioPersonal'))
 EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
 ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.DirectorioPersonal,
 ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.DirectorioPersonal;');

IF NOT EXISTS(SELECT 1 FROM Auditoria.TipoEvento WHERE CodigoEvento='SEG_DIRECTORIO')
 INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
 VALUES('SEG_DIRECTORIO','seguridad','Seguridad',1);

IF NOT EXISTS(SELECT 1 FROM Sistema.Tarea WHERE Codigo='SEG_DIRECTORIO_PERSONAL')
 INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado,HorarioIntervaloSeg)
 VALUES('SEG_DIRECTORIO_PERSONAL',N'Sincroniza cambios aprobados de personal','Seguridad','Cada minuto',0,5,'A',60);

IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'SEG-DIRECTORIO'
      AND (BaseObjetivo <> 'seguridad' OR RolesEjecucion <> N'["ADMIN"]'
           OR PermisoAprobacion <> N'seg:directorio:aprobar' OR EsSensible <> 1 OR Estado <> 'A')
)
    THROW 57613, 'La configuracion existente de SEG-I04 es incompatible.', 1;

IF NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
    WHERE CodigoTransaccion = 'SEG-DIRECTORIO'
)
    INSERT INTO Seguridad.TransaccionesInterfaz
        (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
         PermisoAprobacion, EsSensible, Estado)
    VALUES ('SEG-DIRECTORIO', N'Cambio del directorio corporativo', 'Seguridad', 'seguridad',
            N'["ADMIN"]', N'seg:directorio:aprobar', 1, 'A');
COMMIT TRANSACTION;
