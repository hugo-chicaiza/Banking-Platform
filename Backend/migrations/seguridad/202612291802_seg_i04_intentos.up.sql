-- multientidad: por-entidad
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57952,'Base no confirmada.',1;
DECLARE @e smallint=TRY_CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));
IF @e IS NULL THROW 57953,'Falta la entidad.',1;
UPDATE Organizacion.Usuarios SET UmbralPersonal=3 WHERE IdEntidad=@e AND UmbralPersonal>3;
