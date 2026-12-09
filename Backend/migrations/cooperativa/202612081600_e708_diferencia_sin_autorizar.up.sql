/* CooperativaDB · E7-08/E7-09. Un faltante o sobrante se cuenta antes de autorizarse:
   CK_CuadreCaja_AutorizadorDiferencia obligaba a tener autorizador al contar, y todo
   conteo con diferencia fallaba con el error 547. La autorización pasa a exigirse al
   cerrar la jornada. No modifica filas. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57963, N'Confirme la base destino del recuento E7-08.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE object_id=OBJECT_ID(N'Caja.CK_CuadreCaja_AutorizadorDiferencia',N'C')
      AND definition<>N'([EstadoCuadre]=''CUADRADO'' OR [EstadoCuadre]=''PENDIENTE'' OR [IdAutorizadoPor] IS NOT NULL)'
)
    THROW 57963, N'CK_CuadreCaja_AutorizadorDiferencia cambió: revísela antes de retirarla.', 1;
IF EXISTS (
    SELECT 1 FROM Caja.CuadreCaja AS c
    JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja=c.IdJornadaCaja
    WHERE j.Estado='CERRADA' AND c.IdAutorizadoPor IS NULL AND c.EstadoCuadre IN ('FALTANTE','SOBRANTE')
)
    THROW 57963, N'Hay jornadas cerradas con una diferencia sin autorizar.', 1;
IF OBJECT_ID(N'Caja.CK_CuadreCaja_AutorizadorDiferencia',N'C') IS NOT NULL
    ALTER TABLE Caja.CuadreCaja DROP CONSTRAINT CK_CuadreCaja_AutorizadorDiferencia;
EXEC(N'CREATE OR ALTER TRIGGER Caja.trg_JornadasCaja_DiferenciaAutorizada ON Caja.JornadasCaja
AFTER UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF UPDATE(Estado) AND EXISTS (
        SELECT 1 FROM inserted AS i
        JOIN deleted AS d ON d.IdJornadaCaja=i.IdJornadaCaja
        JOIN Caja.CuadreCaja AS c ON c.IdJornadaCaja=i.IdJornadaCaja
        WHERE i.Estado=''CERRADA'' AND d.Estado<>''CERRADA''
          AND c.IdAutorizadoPor IS NULL AND c.EstadoCuadre IN (''FALTANTE'',''SOBRANTE'')
    )
        THROW 57963, N''La jornada tiene una diferencia de caja sin autorizar.'', 1;
END');
COMMIT;
