-- multientidad: una-vez
/* #933 · Devuelve los seis enlaces, el disparador de reglas del desembolso y quita los dos
   disparadores nuevos. Si ya se unieron fichas con créditos, los enlaces anteriores no admiten
   esos datos y no se cambia nada. */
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

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @enlaces TABLE (
        Nombre sysname COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Hija nvarchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
        Padre nvarchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
        -- Pares de columnas (hija>padre)
        Pares nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL);
    INSERT @enlaces VALUES
        (N'FK_Tarjeta_CuentaCliente', N'Tarjeta.Tarjeta', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad'),
        (N'FK_CreditoDesembolso_CuentaCliente', N'Credito.CreditoDesembolso', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuentaDesembolso>IdCuenta,IdEntidad>IdEntidad'),
        (N'FK_AbsorcionNumero_Cuenta', N'Sistema.AbsorcionNumero', N'Cuentas.Cuenta',
         N'IdCliente>IdCliente,IdCuenta>IdCuenta,IdEntidad>IdEntidad'),
        (N'FK_CreditoSolicitud_SituacionCliente', N'Credito.CreditoSolicitud', N'Credito.SituacionFinanciera',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdSituacion>IdSituacion'),
        (N'FK_CreditoSolicitud_BuroCliente', N'Credito.CreditoSolicitud', N'Credito.ReporteBuro',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdReporteBuro>IdReporte'),
        (N'FK_CreditoDesembolso_Solicitud', N'Credito.CreditoDesembolso', N'Credito.CreditoSolicitud',
         N'IdCliente>IdCliente,IdEntidad>IdEntidad,IdSolicitud>IdSolicitud,IdTipoCredito>IdTipoCredito');
    DECLARE @nombre sysname, @columnas nvarchar(400), @sql nvarchar(max);
    WHILE EXISTS (SELECT 1 FROM @enlaces)
    BEGIN
        SELECT TOP (1) @nombre = e.Nombre, @columnas = p.Hijas,
            @sql = CONCAT(
                N'ALTER TABLE ', e.Hija, N' DROP CONSTRAINT ', e.Nombre, N'; ',
                N'ALTER TABLE ', e.Hija, N' WITH CHECK ADD CONSTRAINT ', e.Nombre,
                N' FOREIGN KEY (', p.Hijas, N') REFERENCES ', e.Padre, N' (', p.Padres, N')', N';')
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
            LEFT JOIN STRING_SPLIT(e.Pares, N',') AS s
                ON STUFF(s.value, 1, CHARINDEX(N'>', s.value), N'')
                    = COL_NAME(k.object_id, k.column_id) COLLATE Latin1_General_100_BIN2
            WHERE x.object_id = OBJECT_ID(e.Padre) AND x.is_unique = 1 AND x.has_filter = 0
              AND x.is_disabled = 0
            GROUP BY x.index_id
            HAVING SUM(CASE WHEN s.value IS NULL THEN 1 ELSE 0 END) = 0
               AND COUNT(*) = (SELECT COUNT(*) FROM STRING_SPLIT(e.Pares, N','))
            ORDER BY x.index_id) AS p
        ORDER BY e.Nombre;
        IF @columnas IS NULL
            THROW 58454, N'Falta la clave a la que apunta un enlace entre cuentas, tarjetas y créditos.', 1;
        EXEC(@sql);
        DELETE @enlaces WHERE Nombre = @nombre;
    END;

    ALTER TABLE Credito.CreditoSolicitud DROP CONSTRAINT IF EXISTS UQ_CreditoSolicitud_TipoCredito;

    DROP TRIGGER IF EXISTS Credito.trg_CreditoSolicitud_TitularBuro;
    DROP TRIGGER IF EXISTS Credito.trg_CreditoDesembolso_Titular;

    DECLARE @reglas nvarchar(max) =
        OBJECT_DEFINITION(OBJECT_ID(N'Credito.trg_CreditoDesembolso_Reglas', N'TR'));
    DECLARE @fin nvarchar(40) = N'/* CLI-I02.3 fin */';
    DECLARE @desde int = CHARINDEX(N'/* CLI-I02.3 inicio', @reglas),
            @hasta int = CHARINDEX(@fin, @reglas);
    IF @desde > 0 AND @hasta > @desde
    BEGIN
        -- También el salto de línea y la sangría que lo precedían
        SET @desde = CHARINDEX(N'SET NOCOUNT ON;', @reglas) + LEN(N'SET NOCOUNT ON;');
        SET @reglas = STUFF(@reglas, @desde, @hasta + LEN(@fin) - @desde, N'');
        SET @reglas = STUFF(@reglas, CHARINDEX(N'CREATE', @reglas), 6, N'ALTER');
        EXEC(@reglas);
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    IF ERROR_NUMBER() = 547
        THROW 58458, N'Hay fichas unidas con créditos; los enlaces anteriores no los admiten.', 1;
    THROW;
END CATCH;
