/* PAR-I09.1 · Un número anterior devuelve el cliente y su cuenta solo en la cooperativa
   destino, y no se repite para el mismo origen. Solo para el ensayo: no deja datos. */
SET NOCOUNT ON;
SET XACT_ABORT OFF;
DECLARE @cliente int, @cuenta int, @abs int, @repetido bit = 0;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;
SELECT TOP (1) @cliente = IdCliente, @cuenta = IdCuenta FROM Cuentas.Cuenta ORDER BY IdCuenta;
IF @cuenta IS NULL
BEGIN
    EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = NULL;
    RETURN;
END;
BEGIN TRANSACTION;
INSERT Sistema.Absorcion (CodigoOrigen, NombreOrigen, FechaCorte, CreadoPor)
VALUES ('ENSAYO', N'Ensayo', '2026-01-01', 1);
SET @abs = SCOPE_IDENTITY();
INSERT Sistema.AbsorcionNumero (IdAbsorcion, CodigoOrigen, Tipo, NumeroAnterior, IdCliente)
VALUES (@abs, 'ENSAYO', 'CLIENTE', 'A-001', @cliente);
INSERT Sistema.AbsorcionNumero (IdAbsorcion, CodigoOrigen, Tipo, NumeroAnterior, IdCliente, IdCuenta)
VALUES (@abs, 'ENSAYO', 'CUENTA', 'A-001', @cliente, @cuenta);
DECLARE @hallados int = (SELECT COUNT(*) FROM Sistema.AbsorcionNumero WHERE NumeroAnterior = 'A-001');
BEGIN TRY
    INSERT Sistema.AbsorcionNumero (IdAbsorcion, CodigoOrigen, Tipo, NumeroAnterior, IdCliente)
    VALUES (@abs, 'ENSAYO', 'CLIENTE', 'A-001', @cliente);
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() = 2627 SET @repetido = 1;
END CATCH;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 2;
DECLARE @ajenos int = (SELECT COUNT(*) FROM Sistema.AbsorcionNumero);
IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = NULL;
IF @hallados <> 2 THROW 57954, N'El numero anterior no devuelve cliente y cuenta.', 1;
IF @repetido = 0 THROW 57954, N'Se repitio un numero anterior del mismo origen.', 1;
IF @ajenos <> 0 THROW 57954, N'La cooperativa 2 ve numeros anteriores de la 1.', 1;
