-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Confirme SeguridadDB.',1;
BEGIN TRANSACTION;
IF COL_LENGTH('Organizacion.Usuarios','IngresoPersonalUTC') IS NULL
 ALTER TABLE Organizacion.Usuarios ADD IngresoPersonalUTC datetime2 NULL;
IF COL_LENGTH('Seguridad.EventoPersonal','OrigenUTC') IS NULL
 ALTER TABLE Seguridad.EventoPersonal ADD OrigenUTC datetime2 NULL;
-- Un flujo de infraestructura por cliente WorkOS. Sin cuerpos, usuarios ni organizaciones.
IF OBJECT_ID('Seguridad.CursorWorkOS','U') IS NULL
BEGIN
 CREATE TABLE Seguridad.CursorWorkOS(
    Cliente binary(32) PRIMARY KEY, UltimoEvento varchar(100) NULL,
    DesdeUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(), ConsultaUTC datetime2 NULL,
    UltimoOrigenUTC datetime2 NULL);
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Técnica',
 @level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'CursorWorkOS';
END;
IF OBJECT_ID('Seguridad.RecepcionWorkOS','U') IS NULL
BEGIN
 CREATE TABLE Seguridad.RecepcionWorkOS(
    Cliente binary(32) NOT NULL, Evento varchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
    OrigenUTC datetime2 NOT NULL, Resultado varchar(32) NOT NULL,
    RecibidoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    PRIMARY KEY(Cliente, Evento));
 EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Técnica',
 @level0type=N'SCHEMA',@level0name=N'Seguridad',@level1type=N'TABLE',@level1name=N'RecepcionWorkOS';
END;
IF NOT EXISTS(SELECT 1 FROM Sistema.Tarea WHERE Codigo='SEG_EVENTOS_WORKOS')
 INSERT Sistema.Tarea(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado,HorarioIntervaloSeg)
 VALUES('SEG_EVENTOS_WORKOS',N'Consumir eventos de AuthKit','Seguridad','Cada minuto',0,5,'I',60);
COMMIT;
