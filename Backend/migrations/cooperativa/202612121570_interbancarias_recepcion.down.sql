SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 58240,N'Confirme la base destino interbancaria.',1;
BEGIN TRANSACTION;
IF COL_LENGTH('Transacciones.TransferenciaRecibida','Validacion') IS NOT NULL
BEGIN
    IF EXISTS(SELECT 1 FROM Transacciones.LoteInterbancario WITH(TABLOCKX,HOLDLOCK) WHERE Sentido='E')
       OR EXISTS(SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK)
                 JOIN Parametros.ParametroValor v WITH(HOLDLOCK) ON v.IdParametro=p.IdParametro
                 WHERE p.Clave IN ('TIB_ARCHIVO_MAX_BYTES','TIB_ARCHIVO_MAX_LINEAS')
                 AND (v.IdSolicitud IS NOT NULL OR v.CreadoPor IS NOT NULL OR v.IdAgencia IS NOT NULL
                      OR v.VigenciaDesde<>'20260101' OR v.VigenciaHasta IS NOT NULL
                      OR v.Valor<>CASE p.Clave WHEN 'TIB_ARCHIVO_MAX_BYTES' THEN '1048576' ELSE '5000' END))
        THROW 58243,N'La reversión eliminaría evidencia o configuración de recepción.',1;
    DROP TRIGGER Transacciones.TR_TIB_Lote_Entrada_Congelada,Transacciones.TR_TIB_Recibida_Contenido;
    DROP INDEX UX_TIB_Lote_ArchivoEntrada ON Transacciones.LoteInterbancario;
    DROP INDEX UX_TIB_Recibida_ReferenciaActiva ON Transacciones.TransferenciaRecibida;
    ALTER TABLE Transacciones.LoteInterbancario DROP COLUMN HuellaValidacion, IdSolicitudRecepcion;
    ALTER TABLE Transacciones.TransferenciaRecibida DROP COLUMN Validacion;
    DELETE v FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
    WHERE p.Clave IN ('TIB_ARCHIVO_MAX_BYTES','TIB_ARCHIVO_MAX_LINEAS');
    DELETE Parametros.Parametro WHERE Clave IN ('TIB_ARCHIVO_MAX_BYTES','TIB_ARCHIVO_MAX_LINEAS');
END;
COMMIT TRANSACTION;
