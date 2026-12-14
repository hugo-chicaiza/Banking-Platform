SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58220, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.InterbancariaResultado', N'U') IS NOT NULL
BEGIN
    IF EXISTS(SELECT 1 FROM Transacciones.LoteInterbancario WITH(TABLOCKX,HOLDLOCK) WHERE Sentido='S')
        OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaResultado WITH(TABLOCKX,HOLDLOCK))
        OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaConciliacion WITH(TABLOCKX,HOLDLOCK))
        OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaAuxiliar WITH(TABLOCKX,HOLDLOCK))
        OR EXISTS(SELECT 1 FROM Catalogo.InterbancariaMotivoRechazo WITH(TABLOCKX,HOLDLOCK))
        OR EXISTS(SELECT 1 FROM Transacciones.InterbancariaEvento WITH(HOLDLOCK)
                  WHERE Evento='TIB_RECORDATORIO_NO_ENVIADAS')
        OR EXISTS(SELECT 1 FROM Parametros.Parametro p WITH(UPDLOCK,HOLDLOCK)
                  JOIN Parametros.ParametroValor v WITH(HOLDLOCK) ON v.IdParametro=p.IdParametro
                  WHERE p.Clave IN ('TIB_HORA_CORTE','TIB_COMISION_DEVUELVE_EN_RECHAZO'))
        THROW 58224,N'La reversión eliminaría configuración, órdenes o evidencia interbancaria.',1;
    DROP TRIGGER Transacciones.TR_TIB_Conciliacion_Inmutable,
                 Transacciones.TR_TIB_Resultado_Decision_Inmutable,
                 Transacciones.TR_TIB_Orden_Vinculo_Inmutable, Transacciones.TR_TIB_Lote_Salida_Inmutable;
    DROP INDEX UX_TIB_Lote_CorteSalida ON Transacciones.LoteInterbancario;
    DROP INDEX UX_TIB_Evento_Recordatorio ON Transacciones.InterbancariaEvento;
    DROP TABLE Transacciones.InterbancariaConciliacion, Transacciones.InterbancariaAuxiliar,
               Transacciones.InterbancariaResultado, Catalogo.InterbancariaMotivoRechazo;
    DELETE Parametros.Parametro WHERE Clave IN ('TIB_HORA_CORTE','TIB_COMISION_DEVUELVE_EN_RECHAZO');
END;
COMMIT TRANSACTION;
