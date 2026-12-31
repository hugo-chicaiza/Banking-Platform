-- multientidad: una-vez
/* PAR-I09.2 (#895) · Movimiento y asiento con los que entran los saldos absorbidos.
   El asiento no es manual: usa las cuentas de depósitos, que solo admiten automáticos. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57954, N'Confirme la base destino.', 1;
IF OBJECT_ID(N'Sistema.AbsorcionCarga') IS NULL
    THROW 57954, N'Se requiere la migracion de carga de la absorcion (PAR-I09.2).', 1;
IF NOT EXISTS (SELECT 1 FROM Canal.Canal WHERE CodigoCanal = 'SIS' AND Estado = 'A')
    THROW 57954, N'Falta el canal SIS activo.', 1;

BEGIN TRANSACTION;

INSERT Transacciones.TipoTransaccion (CodigoTipo, Nombre, Naturaleza, AfectaSaldo)
SELECT 'Saldo_Apertura', N'Saldo de apertura por absorción', 'C', 1
WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoTipo = 'Saldo_Apertura');

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento,
     CodigoMovimientoCaja, PrefijoComprobante)
SELECT 'Saldo_Apertura', c.IdCanal, 1, '210000', 'APERTURA_ABSORCION', NULL, 'APE'
FROM Canal.Canal AS c
WHERE c.CodigoCanal = 'SIS' AND c.Estado = 'A' AND NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal AS t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.CodigoTipo = 'Saldo_Apertura' AND t.IdCanal = c.IdCanal);

INSERT Contabilidad.TiposAsiento
    (Codigo, Nombre, Descripcion, EsManual, Estado, RequiereAprobacion, Modulo)
SELECT 'APERTURA_ABSORCION', 'Apertura por absorción',
       'Saldos de una entidad absorbida', 0, 'A', 0, 'Contabilidad'
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK, HOLDLOCK)
                  WHERE Codigo = 'APERTURA_ABSORCION');

COMMIT TRANSACTION;
