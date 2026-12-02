/* E7-01 · Metadatos de operación declarados por catálogo.
   - TipoTransaccion.EsReversible / RequierePresencia: NULL = política pendiente de definir
     (los consume el reverso, fuera de E7-01/03/04). No se infieren ni se tocan históricos.
   - TipoTransaccionCanal.PrefijoComprobante: prefijo del comprobante por tipo y canal. Se
     siembra 'VEN' solo en las filas de ventanilla, que es el valor que hoy fija el código.
   - Transaccion.MotivoReverso: lo escribe el reverso (fuera de alcance).
   La idempotencia NO se duplica aquí: ya la cubren ClaveIdempotencia
   (202612011300, única por canal) y la huella de ReintentoVentanilla (202612010900). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57442, 'Confirme la base destino de los metadatos de E7-01.', 1;
IF OBJECT_ID(N'Transacciones.TipoTransaccionCanal', N'U') IS NULL
    THROW 57443, 'Falta Transacciones.TipoTransaccionCanal (202612011400).', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Transacciones.TipoTransaccion', N'EsReversible') IS NULL
    ALTER TABLE Transacciones.TipoTransaccion ADD EsReversible bit NULL;
IF COL_LENGTH(N'Transacciones.TipoTransaccion', N'RequierePresencia') IS NULL
    ALTER TABLE Transacciones.TipoTransaccion ADD RequierePresencia bit NULL;
IF COL_LENGTH(N'Transacciones.TipoTransaccionCanal', N'PrefijoComprobante') IS NULL
    ALTER TABLE Transacciones.TipoTransaccionCanal ADD PrefijoComprobante varchar(3) NULL;  -- tres letras (CK_E7401_PrefijoComprobante)
IF COL_LENGTH(N'Transacciones.Transaccion', N'MotivoReverso') IS NULL
    ALTER TABLE Transacciones.Transaccion ADD MotivoReverso varchar(300) NULL;
COMMIT;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.CK_E7401_PrefijoComprobante', N'C') IS NULL
    EXEC(N'ALTER TABLE Transacciones.TipoTransaccionCanal WITH CHECK
           ADD CONSTRAINT CK_E7401_PrefijoComprobante CHECK (
               PrefijoComprobante IS NULL
               OR PrefijoComprobante COLLATE Latin1_General_100_BIN2 LIKE ''[A-Z][A-Z][A-Z]''
           );');
EXEC(N'UPDATE c SET PrefijoComprobante = ''VEN''
       FROM Transacciones.TipoTransaccionCanal c WITH (UPDLOCK, HOLDLOCK)
       JOIN Canal.Canal canal ON canal.IdCanal = c.IdCanal
       WHERE canal.CodigoCanal = ''VENT'' AND c.CodigoTipo IN (''Deposito'', ''Retiro'')
         AND c.PrefijoComprobante IS NULL;');
COMMIT;
