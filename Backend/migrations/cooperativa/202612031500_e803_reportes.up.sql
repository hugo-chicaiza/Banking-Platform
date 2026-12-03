/* E8-03 #414 · Motor de reportes (CooperativaDB). Aditiva.
   - Reportes.Definicion: roles que lo consultan (lista separada por comas; sin permisos nuevos en WorkOS), límites y formatos de cada reporte; la consulta, columnas y enmascarado viven en código.
     No se siembran filas: las agrega cada historia de reporte (E8-04 a E8-08, E9-17).
   - Reportes.Ejecucion: quién ejecutó qué, solo inserción. La app entra como dbo: DENY no la limita, el disparador sí.
   - Parámetros REP_FILAS_MAX_CSV y REP_FILAS_MAX_PDF: tope global; rige el menor entre este y el del reporte. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57801,'Falta confirmar la base destino de E8-03.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57801,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
BEGIN TRY
 IF SCHEMA_ID('Reportes') IS NULL EXEC(N'CREATE SCHEMA Reportes');
 IF OBJECT_ID('Reportes.Definicion','U') IS NULL
  CREATE TABLE Reportes.Definicion(
   Codigo varchar(10) NOT NULL CONSTRAINT PK_ReporteDefinicion PRIMARY KEY,
   Nombre varchar(100) NOT NULL, Modulo varchar(30) NOT NULL, Roles varchar(120) NOT NULL,
   RangoMaximoDias int NOT NULL CONSTRAINT CK_ReporteDefinicion_Rango CHECK (RangoMaximoDias > 0),
   FilasMaximas int NOT NULL CONSTRAINT CK_ReporteDefinicion_Filas CHECK (FilasMaximas > 0),
   Formatos varchar(20) NOT NULL CONSTRAINT CK_ReporteDefinicion_Formatos CHECK (Formatos IN ('CSV','PDF','CSV,PDF')),
   Estado char(1) NOT NULL CONSTRAINT DF_ReporteDefinicion_Estado DEFAULT ('A') CONSTRAINT CK_ReporteDefinicion_Estado CHECK (Estado IN ('A','I')));
 IF OBJECT_ID('Reportes.Ejecucion','U') IS NULL
 BEGIN
  CREATE TABLE Reportes.Ejecucion(
   IdEjecucion bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_ReporteEjecucion PRIMARY KEY,
   Codigo varchar(10) NOT NULL CONSTRAINT FK_ReporteEjecucion_Definicion REFERENCES Reportes.Definicion(Codigo),
   UsuarioID int NOT NULL, IdAgencia char(3) NULL,
   FechaUTC datetime2 NOT NULL CONSTRAINT DF_ReporteEjecucion_Fecha DEFAULT (SYSUTCDATETIME()),
   Filtros nvarchar(1000) NOT NULL, Filas int NOT NULL,
   Formato varchar(5) NOT NULL CONSTRAINT CK_ReporteEjecucion_Formato CHECK (Formato IN ('Vista','CSV','PDF')),
   DuracionMs int NOT NULL,
   Resultado varchar(10) NOT NULL CONSTRAINT CK_ReporteEjecucion_Resultado CHECK (Resultado IN ('Exitoso','Rechazado','Fallido')),
   IdCorrelacion varchar(64) NULL);
  CREATE INDEX IX_ReporteEjecucion_Fecha ON Reportes.Ejecucion(FechaUTC, Codigo);
 END;
 EXEC(N'CREATE OR ALTER TRIGGER Reportes.trg_Ejecucion_SoloInsercion ON Reportes.Ejecucion AFTER UPDATE, DELETE AS
  BEGIN SET NOCOUNT ON; THROW 57802, N''Las ejecuciones de reportes no se modifican ni se eliminan.'', 1; END');

 INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,EsSensible)
 SELECT s.Clave,'Reportes',s.Descripcion,'Entero','filas',1,1
 FROM (VALUES ('REP_FILAS_MAX_CSV',N'Máximo de filas de una exportación CSV'),
              ('REP_FILAS_MAX_PDF',N'Máximo de filas de una exportación PDF')) AS s(Clave,Descripcion)
 WHERE NOT EXISTS(SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK,HOLDLOCK) WHERE p.Clave=s.Clave);
 INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
 SELECT p.IdParametro,s.Valor,'20260101',NULL
 FROM (VALUES ('REP_FILAS_MAX_CSV','50000'),('REP_FILAS_MAX_PDF','2000')) AS s(Clave,Valor)
 JOIN Parametros.Parametro p ON p.Clave=s.Clave
 WHERE NOT EXISTS(SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro);
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
