/* E1-11 (#368) · Límites operativos institucionales (Parametros.LimiteOperacion).
   Separada de 202611301630_parametros_e111: los feriados ya están en develop (#619, #620) y no
   necesitan cambios de esquema; esta migración NO toca Contabilidad.Feriado ni el calendario.

   Consumidores:
   - E1-11 (parametros/limites.py): alta, sustitución (cierra la vigencia anterior el día previo)
     y edición, con aprobación E0-08 y evento PAR_LIMITE_REGISTRADO.
   - E7-01 (usp_AutorizarOperacion, 202612021400): capa institucional por fecha contable, con la
     precedencia agencia > grupo > global y desempate por VigenciaDesde e IdLimiteOperacion.
   - cuentas.repository.limite_institucional: misma consulta y precedencia.

   Si la tabla ya existe (aplicación previa de 202611301630 en un laboratorio), solo agrega lo
   que falte. Idempotente y atómica: tabla, restricciones e índices en una sola transacción. */
-- Transacción previa: se rechaza sin tocarla (XACT_ABORT apagado para que THROW no la revierta).
-- El ejecutor E0-01 abre la suya (pyodbc sin autocommit): aplicar con sqlcmd/SSMS en autocommit.
SET XACT_ABORT OFF;
IF @@TRANCOUNT <> 0
    THROW 57719, N'Ejecute la migración sin una transacción previa.', 1;
SET XACT_ABORT ON;
SET NOCOUNT ON;
-- Base destino: confirmada en SESSION_CONTEXT y con el nombre de la base institucional. Un
-- laboratorio local (no Azure, nombre con _Lab) exige además autorización explícita:
-- EXEC sys.sp_set_session_context N'migration_lab_database', <nombre del laboratorio>.
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57712, N'Confirme la base destino de los límites operativos de E1-11.', 1;
IF DB_NAME() <> N'CooperativaDB'
   AND NOT (COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_lab_database')), N'') = DB_NAME()
            AND DB_NAME() LIKE N'%[_]Lab%'
            AND CONVERT(int, SERVERPROPERTY('EngineEdition')) NOT IN (5, 8))
    THROW 57718, N'Solo CooperativaDB o un laboratorio local autorizado explícitamente.', 1;
IF OBJECT_ID(N'Transacciones.TipoTransaccion', N'U') IS NULL
   OR OBJECT_ID(N'Canal.Canal', N'U') IS NULL
   OR OBJECT_ID(N'Organizacion.Agencia', N'U') IS NULL
    THROW 57712, N'Faltan los catálogos de tipo, canal o agencia.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Parametros.LimiteOperacion', N'U') IS NULL
BEGIN
    CREATE TABLE Parametros.LimiteOperacion (
        IdLimiteOperacion int IDENTITY PRIMARY KEY,
        CodigoTipoTransaccion varchar(30) NOT NULL
            REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        IdCanal int NOT NULL REFERENCES Canal.Canal(IdCanal),
        GrupoID int NULL,
        IdAgencia char(3) NULL REFERENCES Organizacion.Agencia(IdAgencia),
        MontoRequiereAprobacion decimal(18,2) NULL,
        MontoMaximoOperacion decimal(18,2) NULL,
        MontoMaximoDiario decimal(18,2) NULL,
        VigenciaDesde date NOT NULL,
        VigenciaHasta date NULL,
        Estado char(1) NOT NULL CONSTRAINT DF_LimiteOperacion_Estado DEFAULT 'A',
        IdSolicitud bigint NULL,
        CreadoPor int NULL,
        FechaCreacion datetime2 NOT NULL CONSTRAINT DF_LimiteOperacion_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT CK_LimiteOperacion_Estado CHECK (Estado IN ('A','C')),
        CONSTRAINT CK_LimiteOperacion_Vigencia CHECK (VigenciaHasta >= VigenciaDesde),
        CONSTRAINT CK_LimiteOperacion_Montos CHECK (
            MontoRequiereAprobacion > 0 AND MontoMaximoOperacion > 0
            AND MontoMaximoDiario > 0 AND (MontoRequiereAprobacion IS NULL OR MontoMaximoOperacion IS NULL OR MontoRequiereAprobacion <= MontoMaximoOperacion)
        )
    );
    -- Sin IX_LimiteOperacion_Busqueda de 202611301630: IX_LimiteOperacion_Vigente la cubre.
END;

-- Al menos un tope o umbral: una fila sin montos no limitaría nada.
IF OBJECT_ID(N'Parametros.CK_LimiteOperacion_AlgunMonto', N'C') IS NULL
    EXEC(N'ALTER TABLE Parametros.LimiteOperacion WITH CHECK ADD CONSTRAINT CK_LimiteOperacion_AlgunMonto
           CHECK (MontoRequiereAprobacion IS NOT NULL OR MontoMaximoOperacion IS NOT NULL
                  OR MontoMaximoDiario IS NOT NULL);');
IF OBJECT_ID(N'Parametros.CK_LimiteOperacion_Grupo', N'C') IS NULL
    EXEC(N'ALTER TABLE Parametros.LimiteOperacion WITH CHECK ADD CONSTRAINT CK_LimiteOperacion_Grupo
           CHECK (GrupoID IS NULL OR GrupoID > 0);');
-- Un solo límite activo por alcance y fecha de inicio (el servicio ya impide solapes).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
               AND name = N'UX_LimiteOperacion_Alcance')
    EXEC(N'CREATE UNIQUE INDEX UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion
           (CodigoTipoTransaccion, IdCanal, GrupoID, IdAgencia, VigenciaDesde)
           WHERE Estado = ''A'';');
-- Cubre la consulta del autorizador y de limite_institucional (filtro, precedencia y montos).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
               AND name = N'IX_LimiteOperacion_Vigente')
    EXEC(N'CREATE INDEX IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion
           (CodigoTipoTransaccion, IdCanal, VigenciaDesde)
           INCLUDE (GrupoID, IdAgencia, VigenciaHasta, MontoRequiereAprobacion,
                    MontoMaximoOperacion, MontoMaximoDiario)
           WHERE Estado = ''A'';');
-- Todo o nada: si falta cualquier pieza, se revierte también la tabla.
IF OBJECT_ID(N'Parametros.CK_LimiteOperacion_AlgunMonto', N'C') IS NULL
   OR OBJECT_ID(N'Parametros.CK_LimiteOperacion_Grupo', N'C') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
                  AND name = N'UX_LimiteOperacion_Alcance' AND is_unique = 1 AND has_filter = 1)
   OR NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'Parametros.LimiteOperacion')
                  AND name = N'IX_LimiteOperacion_Vigente' AND has_filter = 1)
    THROW 57712, N'LimiteOperacion quedó incompleta; no se confirma nada.', 1;
COMMIT;
