SET XACT_ABORT ON;
SET NOCOUNT ON;

IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57917, 'Confirme la base de Seguridad para aplicar E1-07.', 1;
IF OBJECT_ID(N'Seguridad.SesionActividad', N'U') IS NULL
    OR OBJECT_ID(N'Seguridad.SesionInvalidada', N'U') IS NULL
    OR OBJECT_ID(N'Sistema.Tarea', N'U') IS NULL
    THROW 57917, 'Se requiere 202612151032 y el catalogo oficial de tareas.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Seguridad.SesionActividad', N'MotivoVencimiento') IS NULL
    ALTER TABLE Seguridad.SesionActividad ADD MotivoVencimiento varchar(12) NULL;
IF OBJECT_ID(N'Seguridad.CK_SesionActividad_MotivoVencimiento', N'C') IS NULL
    EXEC(N'ALTER TABLE Seguridad.SesionActividad WITH CHECK ADD CONSTRAINT
        CK_SesionActividad_MotivoVencimiento CHECK (MotivoVencimiento IN (''Inactividad'', ''Maximo''));');
IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id=OBJECT_ID(N'Seguridad.SesionActividad')
                 AND name=N'IX_SesionActividad_PendienteVencimiento')
    EXEC(N'CREATE INDEX IX_SesionActividad_PendienteVencimiento
        ON Seguridad.SesionActividad (InicioUTC, HuellaSesion)
        INCLUDE (UltimaActividadUTC, MotivoVencimiento) WHERE MotivoVencimiento IS NULL;');
IF NOT EXISTS (SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = 'SES_CIERRE_VENCIDAS')
    INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, PermiteManual, VentanaEsperadaMin, Estado)
    VALUES ('SES_CIERRE_VENCIDAS', N'Cierra localmente las sesiones vencidas', 'Seguridad',
            N'Cada minuto', 0, 5, 'I');
COMMIT TRANSACTION;
