/* Fija la guarda de sesion que exigen las migraciones cuando se aplican a mano con sqlcmd.
   Va en la MISMA sesion que la migracion, como primer archivo de -i; el operador escribe
   la base destino en -v. -I es obligatorio (QUOTED_IDENTIFIER por el indice filtrado) y
   -f 65001 tambien (sin el, las tildes llegan mal a la base).

     sqlcmd -S <servidor> -d <base> -U <login> -b -I -f 65001 -v BaseDestino=<base> -i scripts/sql/multientidad/confirmar_base.sql,migrations/<carpeta>/<archivo>.up.sql

   Un archivo por ejecucion, en orden de nombre; las .down.sql, en orden inverso.
   Fija ademas la entidad 1: con las politicas activas, sin ella una migracion veria cero
   filas sin ningun error. Los datos de otras entidades no se ven ni se tocan.
   Desplegar el codigo de este cambio ANTES de aplicar las migraciones. */
-- Sin -f 65001 sqlcmd lee mal las tildes y las guarda rotas: se detiene antes de confirmar
IF UNICODE(N'ú') <> 250
    THROW 57952, N'Ejecute sqlcmd con -f 65001.', 1;
EXEC sys.sp_set_session_context @key = N'migration_database', @value = N'$(BaseDestino)';
DECLARE @e smallint = 1;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e;
GO
