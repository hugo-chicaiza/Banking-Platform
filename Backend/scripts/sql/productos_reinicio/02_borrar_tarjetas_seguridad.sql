/* Reinicio del catálogo de productos (2026-11-29) · SeguridadDB.

   Correr DESPUÉS de 01_borrar_productos_cooperativa.sql confirmado: borra los PIN, los
   datos cifrados de tarjeta y los PAN ficticios de tarjetas que ya no existen.
   Por defecto es un ENSAYO; cambie @confirmar a 1 para borrar. */
SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @confirmar bit = 0;

BEGIN TRANSACTION;
DECLARE @resumen TABLE (Tabla sysname, Filas int);

DELETE FROM Tarjetas.CambioPINATMOperacion;   INSERT @resumen SELECT 'Tarjetas.CambioPINATMOperacion', @@ROWCOUNT;
DELETE FROM Tarjetas.TarjetaPIN;              INSERT @resumen SELECT 'Tarjetas.TarjetaPIN', @@ROWCOUNT;
DELETE FROM Tarjetas.TarjetaDatosSeguros;     INSERT @resumen SELECT 'Tarjetas.TarjetaDatosSeguros', @@ROWCOUNT;
DELETE FROM Pruebas.PanFicticio;              INSERT @resumen SELECT 'Pruebas.PanFicticio', @@ROWCOUNT;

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
