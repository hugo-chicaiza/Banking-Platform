-- multientidad: una-vez
/* #931 · Una identificación por cooperativa, el garante unido a la ficha de la persona y el
   registro de fichas unidas. La unicidad vive en Clientes.ClienteDocumento, donde todo cliente
   tiene su documento principal: el pasaporte sólo es único junto con el país que lo emite. Los
   garantes ya registrados se enlazan en 202612301301. Ver docs/CLI-I02-identidad-fusiones.md. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58440, N'Confirme la base destino de CLI-I02.', 1;
IF COL_LENGTH(N'Clientes.ClienteDocumento', N'IdEntidad') IS NULL
    OR COL_LENGTH(N'Credito.Garante', N'IdEntidad') IS NULL
    THROW 58441, N'Faltan los documentos de cliente o los garantes por entidad.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.security_policies
               WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Clientes') AND is_enabled = 1)
    THROW 58441, N'Se requiere la politica de aislamiento activa de Clientes.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. Documento único dentro de cada entidad ----------------------------------------
    DECLARE @unicos TABLE (
        Nombre sysname COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Columnas nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Filtro nvarchar(100) COLLATE Latin1_General_100_BIN2 NOT NULL);
    INSERT @unicos VALUES
        (N'UX_ClienteDocumento_Numero', N'IdEntidad, TipoDocumento, Numero',
         N'([TipoDocumento]<>''PAS'')'),
        (N'UX_ClienteDocumento_Pasaporte', N'IdEntidad, TipoDocumento, CodigoPaisEmision, Numero',
         N'([TipoDocumento]=''PAS'')'),
        (N'UX_ClienteDocumento_Principal', N'IdEntidad, IdCliente', N'([Principal]=(1))');
    -- Los que ya están bien no se tocan
    DELETE u FROM @unicos AS u
    JOIN sys.indexes AS i ON i.object_id = OBJECT_ID(N'Clientes.ClienteDocumento')
        AND i.name = u.Nombre COLLATE Latin1_General_100_BIN2
        AND i.filter_definition = u.Filtro COLLATE Latin1_General_100_BIN2
        AND i.is_unique = 1 AND i.is_disabled = 0
    WHERE u.Columnas COLLATE Latin1_General_100_BIN2 = (
        SELECT STRING_AGG(CONVERT(nvarchar(200), c.name), N', ') WITHIN GROUP (ORDER BY ic.key_ordinal)
        FROM sys.index_columns AS ic
        JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0);
    DECLARE @nombre sysname, @sql nvarchar(max);
    WHILE EXISTS (SELECT 1 FROM @unicos)
    BEGIN
        SELECT TOP (1) @nombre = u.Nombre,
            @sql = CONCAT(N'CREATE UNIQUE INDEX ', u.Nombre, N' ON Clientes.ClienteDocumento (',
                          u.Columnas, N') WHERE ', u.Filtro,
                          CASE WHEN i.index_id IS NOT NULL THEN N' WITH (DROP_EXISTING = ON)' END)
        FROM @unicos AS u
        LEFT JOIN sys.indexes AS i
            ON i.object_id = OBJECT_ID(N'Clientes.ClienteDocumento')
            AND i.name = u.Nombre COLLATE Latin1_General_100_BIN2
        ORDER BY u.Nombre;
        EXEC(@sql);
        DELETE @unicos WHERE Nombre = @nombre;
    END;

    -- 2. El garante apunta a una ficha de su misma entidad -----------------------------
    -- Vale la que ya haya si está vigente e incluye la entidad
    IF NOT EXISTS (
        SELECT f.object_id FROM sys.foreign_keys AS f
        JOIN sys.foreign_key_columns AS fc ON fc.constraint_object_id = f.object_id
        WHERE f.parent_object_id = OBJECT_ID(N'Credito.Garante')
          AND f.referenced_object_id = OBJECT_ID(N'Clientes.Cliente')
          AND f.is_disabled = 0 AND f.is_not_trusted = 0
          AND COL_NAME(fc.parent_object_id, fc.parent_column_id) IN (N'IdCliente', N'IdEntidad')
        GROUP BY f.object_id HAVING COUNT(*) = 2)
        ALTER TABLE Credito.Garante WITH CHECK ADD CONSTRAINT FK_Garante_FichaCliente
            FOREIGN KEY (IdCliente, IdEntidad) REFERENCES Clientes.Cliente (IdCliente, IdEntidad);

    -- 3. Fichas unidas -----------------------------------------------------------------
    IF OBJECT_ID(N'Clientes.PersonaFusion', N'U') IS NULL
    BEGIN
        CREATE TABLE Clientes.PersonaFusion (
            IdEntidad smallint NOT NULL CONSTRAINT DF_PersonaFusion_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdFusion bigint IDENTITY(1,1) NOT NULL,
            IdClientePrincipal int NOT NULL,
            IdClienteRepetido int NOT NULL,
            -- Seguridad.SolicitudAprobacion, en la otra base
            IdSolicitud bigint NOT NULL,
            SolicitadoPor int NOT NULL,
            AprobadoPor int NOT NULL,
            Motivo nvarchar(250) NOT NULL,
            -- Qué se movió a la ficha principal: tablas e identificadores, sin datos personales
            Resumen nvarchar(max) NOT NULL,
            FechaUTC datetime2(3) NOT NULL
                CONSTRAINT DF_PersonaFusion_FechaUTC DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT PK_PersonaFusion PRIMARY KEY (IdEntidad, IdFusion),
            -- Una ficha se une una sola vez; la principal puede recibir varias
            CONSTRAINT UQ_PersonaFusion_Repetido UNIQUE (IdEntidad, IdClienteRepetido),
            CONSTRAINT UQ_PersonaFusion_Solicitud UNIQUE (IdEntidad, IdSolicitud),
            CONSTRAINT FK_PersonaFusion_Principal FOREIGN KEY (IdClientePrincipal, IdEntidad)
                REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
            CONSTRAINT FK_PersonaFusion_Repetido FOREIGN KEY (IdClienteRepetido, IdEntidad)
                REFERENCES Clientes.Cliente (IdCliente, IdEntidad),
            CONSTRAINT CK_PersonaFusion_Fichas CHECK (IdClientePrincipal <> IdClienteRepetido),
            CONSTRAINT CK_PersonaFusion_Aprobador CHECK (SolicitadoPor <> AprobadoPor),
            CONSTRAINT CK_PersonaFusion_Motivo CHECK (LEN(TRIM(Motivo)) > 0),
            CONSTRAINT CK_PersonaFusion_Resumen CHECK (ISJSON(Resumen) = 1)
        );
        CREATE INDEX IX_PersonaFusion_Principal
            ON Clientes.PersonaFusion (IdEntidad, IdClientePrincipal);
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Clientes',
            @level1type=N'TABLE', @level1name=N'PersonaFusion';
        EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.PersonaFusion,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.PersonaFusion;');
        EXEC(N'CREATE TRIGGER Clientes.TR_PersonaFusion_Inmutable ON Clientes.PersonaFusion
            AFTER UPDATE, DELETE AS
            BEGIN
                SET NOCOUNT ON;
                IF EXISTS (SELECT 1 FROM deleted)
                    THROW 58445, N''El registro de fichas unidas no se modifica ni se borra.'', 1;
            END;');
    END;
    IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
        EXEC(N'GRANT SELECT, INSERT ON OBJECT::Clientes.PersonaFusion TO multientidad_aplicacion;');
    IF (SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id = OBJECT_ID(N'Aislamiento.Entidad_Clientes')
          AND target_object_id = OBJECT_ID(N'Clientes.PersonaFusion') AND operation IS NULL
          AND predicate_type_desc IN ('FILTER','BLOCK')) <> 2
        THROW 58443, N'Falta el aislamiento por entidad de las fichas unidas.', 1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    -- El mensaje del motor trae el documento repetido
    IF ERROR_NUMBER() = 1505
        THROW 58442, N'Hay documentos repetidos dentro de una entidad; corrijalos antes.', 1;
    THROW;
END CATCH;
