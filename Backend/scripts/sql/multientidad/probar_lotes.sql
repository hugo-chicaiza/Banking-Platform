/* PAR-I08.1 · Una fila ya aplicada no se vuelve a aplicar, y otra cooperativa no la ve.
   Solo para el ensayo: no deja datos. */
SET NOCOUNT ON;
SET XACT_ABORT OFF;
DECLARE @def int, @lote bigint, @repetida bit = 0, @h binary(32) = HASHBYTES('SHA2_256', 'fila');
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;
BEGIN TRANSACTION;
INSERT Sistema.ArchivoDefinicion (Codigo, Nombre, Proceso, Sentido, Formato, Columnas, CreadoPor)
VALUES ('ensayo_lotes', N'Ensayo', 'CUENTAS', 'IMPORTAR', 'JSON', N'[]', 1);
SET @def = SCOPE_IDENTITY();
INSERT Sistema.Lote (IdDefinicion, NombreArchivo, Huella, CreadoPor) VALUES (@def, N'a', @h, 1);
SET @lote = SCOPE_IDENTITY();
INSERT Sistema.LoteFila (IdLote, IdDefinicion, NumeroFila, Huella, Datos, Estado)
VALUES (@lote, @def, 1, @h, N'{}', 'APLICADA');
INSERT Sistema.Lote (IdDefinicion, NombreArchivo, Huella, CreadoPor) VALUES (@def, N'b', @h, 1);
SET @lote = SCOPE_IDENTITY();
BEGIN TRY
    INSERT Sistema.LoteFila (IdLote, IdDefinicion, NumeroFila, Huella, Datos, Estado)
    VALUES (@lote, @def, 1, @h, N'{}', 'APLICADA');
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() = 2601 SET @repetida = 1;
END CATCH;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 2;
DECLARE @ajenas int = (SELECT COUNT(*) FROM Sistema.LoteFila);
IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = NULL;
IF @repetida = 0 THROW 57954, N'Una fila aplicada se pudo aplicar otra vez.', 1;
IF @ajenas <> 0 THROW 57954, N'La cooperativa 2 ve filas de lotes de la 1.', 1;
