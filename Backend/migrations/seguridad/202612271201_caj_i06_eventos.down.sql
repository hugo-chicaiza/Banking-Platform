-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57941,'Falta confirmar la base destino de auditoria.',1;
IF OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57941,'Se requiere el catalogo de SeguridadDB.',1;
BEGIN TRANSACTION;
DELETE t FROM Auditoria.TipoEvento t
WHERE t.CodigoEvento IN ('CAJ_FICHA','CAJ_FOTO','CAJ_FIRMA','CAJ_FIN_ATENCION','CAJ_DESAFIO','CAJ_REVELAR')
  AND NOT EXISTS (SELECT 1 FROM Auditoria.vw_Bitacora a
                  WHERE COALESCE(a.CodigoEvento,a.NombreAccion)=t.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado='I'
WHERE CodigoEvento IN ('CAJ_FICHA','CAJ_FOTO','CAJ_FIRMA','CAJ_FIN_ATENCION','CAJ_DESAFIO','CAJ_REVELAR');
COMMIT TRANSACTION;
