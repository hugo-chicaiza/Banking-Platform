-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino de la reversión de SEG-I02.', 1;
IF COL_LENGTH(N'Parametros.LimiteOperacion', N'IdClienteLimite') IS NULL RETURN;
IF EXISTS (SELECT 1 FROM Parametros.LimiteOperacion WHERE IdCanal IS NULL)
    THROW 57958, N'La reversión perdería límites compartidos. Conserve esas vigencias antes de revertir.', 1;

BEGIN TRANSACTION;
DROP INDEX IF EXISTS UX_LimiteOperacion_Compartido ON Parametros.LimiteOperacion;
DROP INDEX IF EXISTS UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion;
DROP INDEX IF EXISTS IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion;
ALTER TABLE Parametros.LimiteOperacion
    DROP CONSTRAINT FK_LimiteOperacion_ClienteEntidad, CK_LimiteOperacion_AlcanceCompartido;
ALTER TABLE Parametros.LimiteOperacion DROP COLUMN IdClienteLimite;
ALTER TABLE Parametros.LimiteOperacion ALTER COLUMN IdCanal int NOT NULL;
CREATE UNIQUE INDEX UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion
    (IdEntidad, CodigoTipoTransaccion, IdCanal, GrupoID, IdAgencia, VigenciaDesde)
    WHERE Estado = 'A';
CREATE INDEX IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion
    (CodigoTipoTransaccion, IdCanal, VigenciaDesde)
    INCLUDE (GrupoID, IdAgencia, VigenciaHasta, MontoRequiereAprobacion,
             MontoMaximoOperacion, MontoMaximoDiario)
    WHERE Estado = 'A';
COMMIT TRANSACTION;
