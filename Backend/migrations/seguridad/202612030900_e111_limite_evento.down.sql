/* Solo fuera de producción. El tipo se conserva si ya hay eventos registrados con él.
   Mismas garantías que la UP, evaluadas en orden: sin transacción previa (57719), destino
   confirmado en SESSION_CONTEXT (57717) y SeguridadDB o laboratorio local autorizado (57718). */
SET XACT_ABORT OFF;  -- el THROW no debe revertir la transacción de quien llama
DECLARE @codigo int, @mensaje nvarchar(200);
SELECT TOP (1) @codigo = r.Codigo, @mensaje = r.Mensaje
FROM (VALUES
    (1, 57719, N'Ejecute la reversión sin una transacción previa.',
        IIF(@@TRANCOUNT = 0, 0, 1)),
    (2, 57717, N'Confirme la base destino de la reversión.',
        IIF(ISNULL(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') = DB_NAME(), 0, 1)),
    -- Laboratorio local: autorizado en SESSION_CONTEXT, con _Lab en el nombre y fuera de Azure SQL.
    (3, 57718, N'Solo SeguridadDB o un laboratorio local autorizado explícitamente.',
        IIF(DB_NAME() = N'SeguridadDB'
            OR (ISNULL(CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')), N'') = DB_NAME()
                AND DB_NAME() LIKE N'%[_]Lab%' AND SERVERPROPERTY('EngineEdition') NOT IN (5, 8)), 0, 1))
) r (Orden, Codigo, Mensaje, Incumple)
WHERE r.Incumple = 1
ORDER BY r.Orden;
IF @codigo IS NOT NULL
    THROW @codigo, @mensaje, 1;

SET XACT_ABORT, NOCOUNT ON;
BEGIN TRANSACTION;
DELETE t FROM Auditoria.TipoEvento t
WHERE t.CodigoEvento = 'PAR_LIMITE_REGISTRADO'
  AND NOT EXISTS (SELECT 1 FROM Auditoria.Auditoria a WHERE a.CodigoEvento = t.CodigoEvento)
  AND NOT EXISTS (SELECT 1 FROM Auditoria.EventoPendiente p WHERE p.CodigoEvento = t.CodigoEvento)
  AND NOT EXISTS (SELECT 1 FROM Auditoria.AuditoriaArchivo h WHERE h.CodigoEvento = t.CodigoEvento);
COMMIT;
