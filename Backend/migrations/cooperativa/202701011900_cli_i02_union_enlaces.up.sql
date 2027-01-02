-- multientidad: una-vez
/* #933 · Prepara los enlaces para unir dos fichas de la misma persona. Al cambiar el titular de
   una cuenta o de una declaración financiera, la base mueve en cadena sus tarjetas, desembolsos,
   solicitudes y números anteriores a una absorción, sin suspender ningún enlace ni detener a las demás cooperativas. El reporte de
   buró no se modifica y se queda en su ficha, así que la solicitud y el desembolso dejan de
   compararse por cliente en el enlace: lo exige un disparador al registrarlos.
   Ver docs/CLI-I02-identidad-fusiones.md. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58452, N'Confirme la base destino de CLI-I02.', 1;
IF OBJECT_ID(N'Clientes.PersonaFusion', N'U') IS NULL
    THROW 58453, N'Falta el registro de fichas unidas (202612301300).', 1;
IF OBJECT_ID(N'Sistema.AbsorcionNumero', N'U') IS NULL
    THROW 58453, N'Faltan los números de las entidades absorbidas (202612302200).', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. El desembolso se enlaza con su solicitud sin pasar por el cliente ---------------
    IF NOT EXISTS (SELECT 1 FROM sys.indexes
                   WHERE object_id = OBJECT_ID(N'Credito.CreditoSolicitud')
                     AND name = N'UQ_CreditoSolicitud_TipoCredito')
        ALTER TABLE Credito.CreditoSolicitud ADD CONSTRAINT UQ_CreditoSolicitud_TipoCredito
            UNIQUE (IdSolicitud, IdTipoCredito, IdEntidad);

    -- 2. Los seis enlaces -----------------------------------------------------------------
    DECLARE @enlaces TABLE (
        Nombre sysname COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Hija nvarchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Padre nvarchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
        -- Pares de columnas (hija>padre) por orden alfabético: como están y como quedan
        Antes nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Despues nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Accion nvarchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL);
    INSERT @enlaces VALUES
        (N'FK_Tarjeta_CuentaCliente', N'Tarjeta.Tarjeta', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad', N'CASCADE'),
        (N'FK_CreditoDesembolso_CuentaCliente', N'Credito.CreditoDesembolso', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuentaDesembolso>IdCuenta,IdEntidad>IdEntidad',
         N'IdCliente>IdCliente,IdCuentaDesembolso>IdCuenta,IdEntidad>IdEntidad', N'CASCADE'),
        (N'FK_AbsorcionNumero_Cuenta', N'Sistema.AbsorcionNumero', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad', N'CASCADE'),
        (N'FK_CreditoSolicitud_SituacionCliente', N'Credito.CreditoSolicitud', N'Credito.SituacionFinanciera',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdSituacion>IdSituacion',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdSituacion>IdSituacion', N'CASCADE'),
        (N'FK_CreditoSolicitud_BuroCliente', N'Credito.CreditoSolicitud', N'Credito.ReporteBuro',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdReporteBuro>IdReporte',
         N'IdEntidad>IdEntidad,IdReporteBuro>IdReporte', N'NO_ACTION'),
        (N'FK_CreditoDesembolso_Solicitud', N'Credito.CreditoDesembolso', N'Credito.CreditoSolicitud',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdSolicitud>IdSolicitud,IdTipoCredito>IdTipoCredito',
         N'IdEntidad>IdEntidad,IdSolicitud>IdSolicitud,IdTipoCredito>IdTipoCredito', N'NO_ACTION');

    DECLARE @actuales TABLE (
        Nombre sysname COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Pares nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Accion nvarchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Vigente bit NOT NULL);
    INSERT @actuales
    SELECT f.name,
        (SELECT STRING_AGG(CONVERT(nvarchar(200), CONCAT(
                    COL_NAME(c.parent_object_id, c.parent_column_id), N'>',
                    COL_NAME(c.referenced_object_id, c.referenced_column_id))), N',')
                WITHIN GROUP (ORDER BY COL_NAME(c.parent_object_id, c.parent_column_id))
         FROM sys.foreign_key_columns AS c WHERE c.constraint_object_id = f.object_id),
        f.update_referential_action_desc,
        CASE WHEN f.is_disabled = 0 AND f.is_not_trusted = 0 THEN 1 ELSE 0 END
    FROM sys.foreign_keys AS f
    JOIN @enlaces AS e ON e.Nombre = f.name COLLATE Latin1_General_100_BIN2
        AND f.parent_object_id = OBJECT_ID(e.Hija) AND f.referenced_object_id = OBJECT_ID(e.Padre)
    WHERE f.delete_referential_action = 0;
    -- Si alguno no es el que se revisó, no se cambia nada
    IF EXISTS (SELECT 1 FROM @enlaces AS e LEFT JOIN @actuales AS a ON a.Nombre = e.Nombre
               WHERE a.Nombre IS NULL OR a.Pares NOT IN (e.Antes, e.Despues))
        THROW 58454, N'Un enlace entre cuentas, tarjetas y créditos no es el esperado.', 1;

    DELETE e FROM @enlaces AS e JOIN @actuales AS a ON a.Nombre = e.Nombre
    WHERE a.Pares = e.Despues AND a.Accion = e.Accion AND a.Vigente = 1;
    DECLARE @nombre sysname, @columnas nvarchar(400), @sql nvarchar(max);
    WHILE EXISTS (SELECT 1 FROM @enlaces)
    BEGIN
        SELECT TOP (1) @nombre = e.Nombre, @columnas = p.Hijas,
            @sql = CONCAT(
                N'ALTER TABLE ', e.Hija, N' DROP CONSTRAINT ', e.Nombre, N'; ',
                N'ALTER TABLE ', e.Hija, N' WITH CHECK ADD CONSTRAINT ', e.Nombre,
                N' FOREIGN KEY (', p.Hijas, N') REFERENCES ', e.Padre, N' (', p.Padres, N')',
                CASE WHEN e.Accion = N'CASCADE' THEN N' ON UPDATE CASCADE' END, N';')
        FROM @enlaces AS e
        OUTER APPLY (
            -- El enlace sigue el orden de la clave a la que apunta: SQL Server no acepta otro
            SELECT TOP (1)
                STRING_AGG(LEFT(s.value, CHARINDEX(N'>', s.value) - 1), N', ')
                    WITHIN GROUP (ORDER BY k.key_ordinal) AS Hijas,
                STRING_AGG(STUFF(s.value, 1, CHARINDEX(N'>', s.value), N''), N', ')
                    WITHIN GROUP (ORDER BY k.key_ordinal) AS Padres
            FROM sys.indexes AS x
            JOIN sys.index_columns AS k ON k.object_id = x.object_id AND k.index_id = x.index_id
                AND k.is_included_column = 0
            LEFT JOIN STRING_SPLIT(e.Despues, N',') AS s
                ON STUFF(s.value, 1, CHARINDEX(N'>', s.value), N'')
                    = COL_NAME(k.object_id, k.column_id) COLLATE Latin1_General_100_BIN2
            WHERE x.object_id = OBJECT_ID(e.Padre) AND x.is_unique = 1 AND x.has_filter = 0
              AND x.is_disabled = 0
            GROUP BY x.index_id
            HAVING SUM(CASE WHEN s.value IS NULL THEN 1 ELSE 0 END) = 0
               AND COUNT(*) = (SELECT COUNT(*) FROM STRING_SPLIT(e.Despues, N','))
            ORDER BY x.index_id) AS p
        ORDER BY e.Nombre;
        IF @columnas IS NULL
            THROW 58454, N'Falta la clave a la que apunta un enlace entre cuentas, tarjetas y créditos.', 1;
        EXEC(@sql);
        DELETE @enlaces WHERE Nombre = @nombre;
    END;

    -- 3. Lo que el enlace ya no compara ---------------------------------------------------
    EXEC(N'CREATE OR ALTER TRIGGER Credito.trg_CreditoSolicitud_TitularBuro
        ON Credito.CreditoSolicitud AFTER INSERT, UPDATE AS
        BEGIN
            SET NOCOUNT ON;
            -- Sólo al registrar la solicitud o al cambiar su reporte: al unir dos fichas el
            -- reporte se queda en la ficha cerrada
            IF EXISTS (SELECT 1 FROM inserted AS i
                       JOIN Credito.ReporteBuro AS b
                         ON b.IdReporte = i.IdReporteBuro AND b.IdEntidad = i.IdEntidad
                       LEFT JOIN deleted AS d
                         ON d.IdSolicitud = i.IdSolicitud AND d.IdEntidad = i.IdEntidad
                       WHERE b.IdCliente <> i.IdCliente
                         AND (d.IdReporteBuro IS NULL OR d.IdReporteBuro <> i.IdReporteBuro))
                THROW 58456, N''El reporte de buró es de otro cliente.'', 1;
        END;');
    EXEC(N'CREATE OR ALTER TRIGGER Credito.trg_CreditoDesembolso_Titular
        ON Credito.CreditoDesembolso AFTER INSERT, UPDATE AS
        BEGIN
            SET NOCOUNT ON;
            -- Al unir dos fichas, la cuenta y la declaración mueven cada una su parte: sólo se
            -- compara al registrar el desembolso o al cambiar su solicitud
            IF EXISTS (SELECT 1 FROM inserted AS i
                       JOIN Credito.CreditoSolicitud AS s
                         ON s.IdSolicitud = i.IdSolicitud AND s.IdEntidad = i.IdEntidad
                       LEFT JOIN deleted AS d
                         ON d.IdDesembolso = i.IdDesembolso AND d.IdEntidad = i.IdEntidad
                       WHERE s.IdCliente <> i.IdCliente
                         AND (d.IdSolicitud IS NULL OR d.IdSolicitud <> i.IdSolicitud))
                THROW 58457, N''La solicitud del desembolso es de otro cliente.'', 1;
        END;');

    -- 4. Las reglas del desembolso no se repiten cuando sólo cambia el titular -------------
    -- El resto del disparador queda como está en la base
    DECLARE @reglas nvarchar(max) =
        OBJECT_DEFINITION(OBJECT_ID(N'Credito.trg_CreditoDesembolso_Reglas', N'TR'));
    DECLARE @inicio nvarchar(40) = N'SET NOCOUNT ON;', @salida nvarchar(max) = N'
            /* CLI-I02.3 inicio: unir dos fichas cambia el titular, no el desembolso */
            IF NOT EXISTS (
                SELECT 1 FROM inserted AS i
                LEFT JOIN deleted AS a ON a.IdDesembolso = i.IdDesembolso AND a.IdEntidad = i.IdEntidad
                WHERE a.IdDesembolso IS NULL OR a.IdCliente = i.IdCliente
                   OR EXISTS (SELECT i.Estado, i.IdSolicitud, i.MontoDesembolsado, i.FechaDesembolso,
                                     i.FechaHoraSistema, i.IdTransaccionDesembolso, i.IdCuentaDesembolso
                              EXCEPT
                              SELECT a.Estado, a.IdSolicitud, a.MontoDesembolsado, a.FechaDesembolso,
                                     a.FechaHoraSistema, a.IdTransaccionDesembolso, a.IdCuentaDesembolso))
                RETURN;
            /* CLI-I02.3 fin */';
    IF @reglas IS NULL OR CHARINDEX(@inicio, @reglas) = 0
        OR LEFT(LTRIM(TRANSLATE(LEFT(@reglas, 50), CONCAT(CHAR(13), CHAR(10), CHAR(9)), N'   ')), 6) <> N'CREATE'
        THROW 58455, N'Falta el disparador de reglas del desembolso.', 1;
    IF CHARINDEX(N'/* CLI-I02.3 inicio', @reglas) = 0
    BEGIN
        SET @reglas = STUFF(@reglas, CHARINDEX(@inicio, @reglas) + LEN(@inicio), 0, @salida);
        SET @reglas = STUFF(@reglas, CHARINDEX(N'CREATE', @reglas), 6, N'ALTER');
        EXEC(@reglas);
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
