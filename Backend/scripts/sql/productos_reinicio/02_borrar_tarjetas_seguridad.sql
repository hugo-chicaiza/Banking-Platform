/* Reinicio del catálogo de productos (2026-11-29) · SeguridadDB.

   Correr DESPUÉS de 01_borrar_productos_cooperativa.sql confirmado: borra los PIN, los
   datos cifrados de tarjeta y los PAN ficticios de las tarjetas que ese script borró.
   Pegue en @idsTarjetas la lista que imprime el script 01 (columna IdsTarjetas).
   Por defecto es un ENSAYO; cambie @confirmar a 1 para borrar. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @confirmar bit = 0;
DECLARE @idsTarjetas nvarchar(max) = N'[]';   -- p. ej. N'[1,2,3]'

IF ISJSON(@idsTarjetas) = 0
    THROW 57534, 'idsTarjetas debe ser una lista JSON de números, p. ej. [1,2,3].', 1;

BEGIN TRANSACTION;
DECLARE @ids TABLE (IdTarjeta bigint PRIMARY KEY);
INSERT @ids SELECT DISTINCT CAST(value AS bigint) FROM OPENJSON(@idsTarjetas);
DECLARE @resumen TABLE (Tabla sysname, Filas int);

DELETE FROM Tarjetas.CambioPINATMOperacion WHERE ID_Tarjeta IN (SELECT IdTarjeta FROM @ids);
INSERT @resumen SELECT 'Tarjetas.CambioPINATMOperacion', @@ROWCOUNT;
DELETE FROM Tarjetas.TarjetaPIN WHERE ID_Tarjeta IN (SELECT IdTarjeta FROM @ids);
INSERT @resumen SELECT 'Tarjetas.TarjetaPIN', @@ROWCOUNT;
DELETE FROM Tarjetas.TarjetaDatosSeguros WHERE ID_Tarjeta IN (SELECT IdTarjeta FROM @ids);
INSERT @resumen SELECT 'Tarjetas.TarjetaDatosSeguros', @@ROWCOUNT;
DELETE FROM Pruebas.PanFicticio WHERE IdTarjeta IN (SELECT IdTarjeta FROM @ids);
INSERT @resumen SELECT 'Pruebas.PanFicticio', @@ROWCOUNT;

SELECT Tabla, Filas FROM @resumen;

IF @confirmar = 1
BEGIN
    COMMIT TRANSACTION;
    PRINT 'Borrado confirmado.';
END
ELSE
BEGIN
    ROLLBACK TRANSACTION;
    PRINT 'Ensayo: no se borró nada (cambie @confirmar a 1 para borrar).';
END;
