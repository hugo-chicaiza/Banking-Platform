SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57963, N'Confirme la base destino del recuento E7-08.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Caja.CuadreCaja WITH (UPDLOCK,HOLDLOCK)
    WHERE EstadoCuadre IN ('FALTANTE','SOBRANTE') AND IdAutorizadoPor IS NULL
)
    THROW 57963, N'Hay diferencias contadas sin autorizar.', 1;
IF OBJECT_ID(N'Caja.CK_CuadreCaja_AutorizadorDiferencia',N'C') IS NULL
    ALTER TABLE Caja.CuadreCaja WITH CHECK ADD CONSTRAINT CK_CuadreCaja_AutorizadorDiferencia
        CHECK (EstadoCuadre='CUADRADO' OR EstadoCuadre='PENDIENTE' OR IdAutorizadoPor IS NOT NULL);
DROP TRIGGER IF EXISTS Caja.trg_JornadasCaja_DiferenciaAutorizada;
COMMIT;
