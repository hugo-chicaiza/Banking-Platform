/* Dev 29/11/2026: CDC (Cuenta Digital, corriente) pasa al prefijo 2201 que pedía la
   solicitud #79, en lugar del 2102 cargado por 20261129_activacion_subproductos_dev.sql.

   - La regla 2102 de CDC queda inactiva. Su secuencia sigue siendo la de CDAA (regla con
     IdReglaSecuencia a ella, solicitud #80), que continúa con el prefijo 2102.
   - Regla nueva de CDC: 2201, 8 dígitos, MODULO_10, sin agencia, con su propia secuencia.
   - La única cuenta abierta (2102000000010, IdCuenta 1017) pasa a 2201000000010: la
     secuencia 1 de la serie nueva, con el verificador recalculado (numeracion_formato).
   Idempotente: si CDC ya tiene la regla 2201 activa, no hace nada.

   trg_E304_Regla_EnUso impide cambiar una regla usada o crear otra en un subproducto con
   cuentas. Se deshabilita solo dentro de esta transacción (autorizado para Dev): el DDL es
   transaccional, así que un fallo lo revierte junto con los cambios y queda habilitado. */
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB' THROW 57520, 'Base destino inesperada.', 1;

DECLARE @sub int = (SELECT s.IdSubProducto FROM ProductosFinancieros.SubProducto s
                    JOIN ProductosFinancieros.Producto p ON p.IdProducto = s.IdProducto
                    WHERE s.CodigoSubProducto = 'CDC' AND p.CodigoProducto = 'CTA-COR');
IF @sub IS NULL THROW 57521, 'No se encontró CDC.', 1;

IF EXISTS (SELECT 1 FROM ProductosFinancieros.ReglaNumeracion
           WHERE IdSubProducto = @sub AND Estado = 'A' AND Prefijo = '2201')
    RETURN;

BEGIN TRANSACTION;
DECLARE @anterior int = (SELECT IdReglaNumeracion FROM ProductosFinancieros.ReglaNumeracion WITH (UPDLOCK, HOLDLOCK)
                         WHERE IdSubProducto = @sub AND Estado = 'A' AND Prefijo = '2102');
IF @anterior IS NULL THROW 57522, 'CDC no tiene la regla 2102 activa esperada.', 1;
IF EXISTS (SELECT 1 FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK) WHERE NumeroCuenta LIKE '2201%')
    THROW 57523, 'Ya hay cuentas con el prefijo 2201.', 1;
IF (SELECT COUNT(*) FROM Cuentas.Cuenta WHERE IdSubProducto = @sub) <> 1
   OR NOT EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE IdSubProducto = @sub AND NumeroCuenta = '2102000000010')
    THROW 57524, 'CDC debía tener solo la cuenta 2102000000010.', 1;

DISABLE TRIGGER ProductosFinancieros.trg_E304_Regla_EnUso ON ProductosFinancieros.ReglaNumeracion;

UPDATE ProductosFinancieros.ReglaNumeracion SET Estado = 'I' WHERE IdReglaNumeracion = @anterior;

INSERT ProductosFinancieros.ReglaNumeracion
    (IdSubProducto, Prefijo, LongitudSecuencia, VigenciaDesde, Estado, IncluyeAgencia,
     AlgoritmoVerificador, Usada, IdSolicitud, CreadoPor, IdReglaSecuencia)
VALUES (@sub, '2201', 8, '2026-11-29', 'A', 0, 'MODULO_10', 1, NULL, NULL, NULL);
INSERT ProductosFinancieros.SecuenciaCuenta (IdReglaNumeracion, UltimoNumero) VALUES (SCOPE_IDENTITY(), 1);

UPDATE Cuentas.Cuenta SET NumeroCuenta = '2201000000010'
WHERE IdSubProducto = @sub AND NumeroCuenta = '2102000000010';

ENABLE TRIGGER ProductosFinancieros.trg_E304_Regla_EnUso ON ProductosFinancieros.ReglaNumeracion;
IF EXISTS (SELECT 1 FROM sys.triggers WHERE name = 'trg_E304_Regla_EnUso' AND is_disabled = 1)
    THROW 57525, 'El trigger de reglas en uso no quedó habilitado.', 1;
COMMIT TRANSACTION;
