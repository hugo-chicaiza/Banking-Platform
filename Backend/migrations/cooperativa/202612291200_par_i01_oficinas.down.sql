-- multientidad: una-vez
/* Revierte PAR-I01. Se niega si hay datos registrados en lo que se va a retirar. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme CooperativaDB como destino.', 1;

BEGIN TRY
BEGIN TRANSACTION;
-- Con la politica activa ni dbo ve las filas sin contexto: se apaga para contar las de
-- todas las entidades. Es transaccional; un rechazo la deja como estaba.
ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = OFF);

IF OBJECT_ID(N'Organizacion.ActividadOficina', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Organizacion.ActividadOficina)
        THROW 57992, N'La reversion eliminaria actividades configuradas.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.ActividadOficina,
        DROP BLOCK PREDICATE ON Organizacion.ActividadOficina;');
    DROP TABLE Organizacion.ActividadOficina;
END;
IF OBJECT_ID(N'Organizacion.SegmentoEntidad', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM Organizacion.SegmentoEntidad)
        THROW 57992, N'La reversion eliminaria el historial de segmentos.', 1;
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion
        DROP FILTER PREDICATE ON Organizacion.SegmentoEntidad,
        DROP BLOCK PREDICATE ON Organizacion.SegmentoEntidad;');
    DROP TABLE Organizacion.SegmentoEntidad;
END;
DROP TABLE IF EXISTS Organizacion.LimiteSegmento;

IF COL_LENGTH(N'Organizacion.Agencia', N'CodigoSeps') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Organizacion.Agencia
            WHERE TipoAgencia NOT IN (''Matriz'',''Sucursal'')
               OR COALESCE(CodigoSeps, Responsable, ResolucionApertura, PermisoFuncionamiento,
                           ResolucionCierre) IS NOT NULL
               OR COALESCE(FechaCierre, FechaAvisoCierre, FechaInformeAsambleaApertura,
                           FechaInformeAsambleaCierre) IS NOT NULL)
        THROW 57992, N''La reversion eliminaria datos de oficinas.'', 1;');
    ALTER TABLE Organizacion.Agencia DROP CONSTRAINT CK_Agencia_Tipo;
    ALTER TABLE Organizacion.Agencia WITH CHECK ADD CONSTRAINT CK_Agencia_Tipo
        CHECK (TipoAgencia IN ('Matriz','Sucursal'));
    ALTER TABLE Organizacion.Agencia DROP COLUMN CodigoSeps, Responsable, ResolucionApertura,
        FechaInformeAsambleaApertura, PermisoFuncionamiento, FechaCierre, ResolucionCierre,
        FechaAvisoCierre, CierreDispuestoPorControl, FechaInformeAsambleaCierre;
END;
IF COL_LENGTH(N'Organizacion.Entidad', N'CodigoInterno') IS NOT NULL
BEGIN
    EXEC(N'IF EXISTS (SELECT 1 FROM Organizacion.Entidad
            WHERE COALESCE(CodigoInterno, Direccion, CodigosControl, DatosAdicionales,
                           TipoCooperativa, ReferenciaAutorizacionTerceros) IS NOT NULL)
        THROW 57992, N''La reversion eliminaria datos de la ficha.'', 1;');
    ALTER TABLE Organizacion.Entidad DROP CONSTRAINT CK_Entidad_CodigosControl,
        CK_Entidad_DatosAdicionales, CK_Entidad_TipoCooperativa;
    ALTER TABLE Organizacion.Entidad DROP COLUMN CodigoInterno, Direccion, CodigosControl,
        DatosAdicionales, TipoCooperativa, ReferenciaAutorizacionTerceros;
END;
-- El tipo de asiento se retira solo si ninguna plantilla ni asiento lo usa
DELETE t FROM Contabilidad.TiposAsiento AS t
WHERE t.Codigo = 'ORG_TRASPASO_OFICINA'
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento p
                  WHERE p.IdTipoAsiento = t.IdTipoAsiento)
  AND NOT EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a
                  WHERE a.IdTipoAsiento = t.IdTipoAsiento);
ALTER SECURITY POLICY Aislamiento.Entidad_Organizacion WITH (STATE = ON);
-- CK_CuentaEvento_Tipo conserva ReasignacionOficina: la historia ya puede usarlo.
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
