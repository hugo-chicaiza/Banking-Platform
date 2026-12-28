/* Configuracion de tareas por entidad. Sistema.Tarea sigue siendo el catalogo comun; aqui solo
   va lo que una entidad cambia (NULL o sin fila = el catalogo). No mueve datos. Repetible.
   Reversion: .down.sql. */
-- multientidad: una-vez
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET LOCK_TIMEOUT 10000;
GO
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;
IF COL_LENGTH(N'Sistema.Tarea', N'HorarioHora') IS NULL
    THROW 57950, N'Falta Sistema.Tarea con horario editable (202612162110).', 1;

IF OBJECT_ID(N'Sistema.TareaEntidad', N'U') IS NULL
    CREATE TABLE Sistema.TareaEntidad (
        IdEntidad smallint NOT NULL CONSTRAINT DF_TareaEntidad_IdEntidad
            DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)),
        Codigo varchar(40) NOT NULL CONSTRAINT FK_TareaEntidad_Tarea REFERENCES Sistema.Tarea (Codigo),
        Estado char(1) NULL CONSTRAINT CK_TareaEntidad_Estado CHECK (Estado IN ('A', 'I')),
        Programacion varchar(60) NULL,
        HorarioHora varchar(5) NULL CONSTRAINT CK_TareaEntidad_Hora CHECK
            (HorarioHora LIKE '[01][0-9]:[0-5][0-9]' OR HorarioHora LIKE '2[0-3]:[0-5][0-9]'),
        HorarioIntervaloSeg int NULL CONSTRAINT CK_TareaEntidad_Intervalo CHECK
            (HorarioIntervaloSeg BETWEEN 60 AND 86400),
        CONSTRAINT PK_TareaEntidad PRIMARY KEY CLUSTERED (IdEntidad, Codigo)
    );

DECLARE @t table (Tabla sysname COLLATE DATABASE_DEFAULT, Grupo nvarchar(40) COLLATE DATABASE_DEFAULT);
INSERT INTO @t (Tabla, Grupo) VALUES (N'TareaEntidad', N'Propia');
DECLARE @tabla sysname, @grupo nvarchar(40);
SELECT @tabla = Tabla, @grupo = Grupo FROM @t;
IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
               AND name = N'multientidad' AND major_id = OBJECT_ID(N'Sistema.TareaEntidad'))
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = @grupo,
        @level0type = N'SCHEMA', @level0name = N'Sistema',
        @level1type = N'TABLE', @level1name = @tabla;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
