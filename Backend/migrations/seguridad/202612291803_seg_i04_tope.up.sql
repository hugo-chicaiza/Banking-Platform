-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57952,'Base no confirmada.',1;
BEGIN TRANSACTION;
DECLARE @df sysname;
SELECT @df=d.name FROM sys.default_constraints d
 WHERE d.parent_object_id=OBJECT_ID(N'Organizacion.Usuarios')
 AND COL_NAME(d.parent_object_id,d.parent_column_id)=N'UmbralPersonal';
IF @df IS NOT NULL AND @df<>N'DF_Usuarios_UmbralPersonal'
BEGIN
 DECLARE @sql nvarchar(400)=N'ALTER TABLE Organizacion.Usuarios DROP CONSTRAINT '+QUOTENAME(@df);
 EXEC sys.sp_executesql @sql;
END;
IF @df IS NULL OR @df<>N'DF_Usuarios_UmbralPersonal'
 ALTER TABLE Organizacion.Usuarios ADD CONSTRAINT DF_Usuarios_UmbralPersonal DEFAULT(3) FOR UmbralPersonal;
IF OBJECT_ID(N'Organizacion.CK_Usuarios_UmbralPersonal_1069',N'C') IS NULL
 ALTER TABLE Organizacion.Usuarios WITH CHECK ADD CONSTRAINT CK_Usuarios_UmbralPersonal_1069 CHECK(UmbralPersonal BETWEEN 1 AND 3);
COMMIT;
