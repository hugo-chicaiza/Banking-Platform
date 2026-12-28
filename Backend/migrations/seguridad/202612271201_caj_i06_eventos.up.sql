-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57941,'Falta confirmar la base destino de auditoria.',1;
IF OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57941,'Se requiere el catalogo de SeguridadDB.',1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento (CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT e.Codigo, e.Modulo, 'Sensible', e.EnTransaccion
FROM (VALUES
    ('CAJ_FICHA','caja',1),
    ('CAJ_FOTO','caja',1),
    ('CAJ_FIRMA','caja',1),
    ('CAJ_FIN_ATENCION','caja',1),
    ('CAJ_DESAFIO','caja',1),
    ('CAJ_REVELAR','caja',1)
) AS e(Codigo,Modulo,EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento t WITH (UPDLOCK,HOLDLOCK)
                  WHERE t.CodigoEvento=e.Codigo);
-- La reversa conserva inactivos los tipos con historial.
UPDATE Auditoria.TipoEvento SET Estado='A'
WHERE CodigoEvento IN ('CAJ_FICHA','CAJ_FOTO','CAJ_FIRMA','CAJ_FIN_ATENCION','CAJ_DESAFIO','CAJ_REVELAR')
  AND Modulo='caja' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='I';
IF (SELECT COUNT(*) FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CAJ_FICHA','CAJ_FOTO','CAJ_FIRMA','CAJ_FIN_ATENCION','CAJ_DESAFIO','CAJ_REVELAR')
      AND Modulo='caja' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A') <> 6
    THROW 57941,'Eventos de ficha incompatibles o inactivos.',1;
COMMIT TRANSACTION;
