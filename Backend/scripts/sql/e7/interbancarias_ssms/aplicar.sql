:ON ERROR EXIT
:setvar RutaBackend "C:\REEMPLAZAR\Backend"
:setvar Cooperativa "CooperativaDB_REEMPLAZAR"
:setvar Seguridad "SeguridadDB_REEMPLAZAR"

IF DB_ID(N'$(Cooperativa)') IS NULL OR DB_ID(N'$(Seguridad)') IS NULL
   OR DB_ID(N'$(Cooperativa)') = DB_ID(N'$(Seguridad)')
   OR HAS_DBACCESS(N'$(Cooperativa)') <> 1 OR HAS_DBACCESS(N'$(Seguridad)') <> 1
   OR DATABASEPROPERTYEX(N'$(Cooperativa)', 'Updateability') <> 'READ_WRITE'
   OR DATABASEPROPERTYEX(N'$(Seguridad)', 'Updateability') <> 'READ_WRITE'
    THROW 58260, N'Compruebe que ambas bases estén separadas, accesibles y admitan escritura.', 1;
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121500_interbancarias_infra.up.sql"
GO

USE [$(Seguridad)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\seguridad\202612121510_interbancarias_correlacion.up.sql"
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121520_interbancarias_banderas.up.sql"
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121530_interbancarias_intencion.up.sql"
GO

USE [$(Seguridad)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\seguridad\202612121540_interbancarias_aprobaciones.up.sql"
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121550_interbancarias_envio.up.sql"
GO

USE [$(Seguridad)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\seguridad\202612121560_interbancarias_tareas.up.sql"
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121570_interbancarias_recepcion.up.sql"
GO

USE [$(Seguridad)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\seguridad\202612121580_interbancarias_recepcion.up.sql"
GO

USE [$(Cooperativa)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\cooperativa\202612121590_interbancarias_transito.up.sql"
GO

USE [$(Seguridad)];
GO
DECLARE @base sysname=DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database',@value=@base;
GO
:r "$(RutaBackend)\migrations\seguridad\202612121600_interbancarias_resolucion.up.sql"
GO

EXEC sys.sp_set_session_context @key=N'migration_database',@value=NULL;
GO
