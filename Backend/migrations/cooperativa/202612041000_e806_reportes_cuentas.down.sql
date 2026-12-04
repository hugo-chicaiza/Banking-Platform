/* Reversa de E8-06. Un reporte ya ejecutado no se borra (su historial lo referencia): se desactiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57910,'Falta confirmar la base destino de E8-06.',1;
BEGIN TRANSACTION;
 DELETE d FROM Reportes.Definicion d WHERE d.Codigo IN ('CTA-01','CTA-02')
  AND NOT EXISTS (SELECT 1 FROM Reportes.Ejecucion e WHERE e.Codigo=d.Codigo);
 UPDATE Reportes.Definicion SET Estado='I' WHERE Codigo IN ('CTA-01','CTA-02');

 DELETE v FROM Parametros.ParametroValor v
 JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
 WHERE p.Clave IN ('CTA_INMOVILIZADA_ANIOS_BAJO','CTA_INMOVILIZADA_ANIOS_ALTO','CTA_INMOVILIZADA_PORCENTAJE_SBU','SBU_VALOR')
   AND v.CreadoPor IS NULL;

 DELETE p FROM Parametros.Parametro p
 WHERE p.Clave IN ('CTA_INMOVILIZADA_ANIOS_BAJO','CTA_INMOVILIZADA_ANIOS_ALTO','CTA_INMOVILIZADA_PORCENTAJE_SBU','SBU_VALOR')
   AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro);
COMMIT TRANSACTION;
