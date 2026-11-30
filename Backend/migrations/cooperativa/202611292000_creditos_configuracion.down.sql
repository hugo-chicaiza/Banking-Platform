SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino de E9-01.', 1;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM Credito.Configuracion WHERE IdSolicitud IS NOT NULL)
   OR EXISTS (
       SELECT 1 FROM Parametros.Parametro p
       JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
       WHERE p.Modulo='Creditos' AND v.IdSolicitud IS NOT NULL
   )
    THROW 57531, 'La reversión requiere conservar las configuraciones aprobadas.', 1;

DROP TRIGGER Credito.trg_ParametroPolitica_SoloLectura;
DROP FUNCTION Credito.fn_PoliticaVigente;
DROP FUNCTION Credito.fn_TasasConfiguradas;
DROP FUNCTION Credito.fn_ConfiguracionVigente;
DROP TABLE Credito.Configuracion;
DELETE v FROM Parametros.ParametroValor v
JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro WHERE p.Modulo='Creditos';
DELETE FROM Parametros.Parametro WHERE Modulo='Creditos';
COMMIT TRANSACTION;
