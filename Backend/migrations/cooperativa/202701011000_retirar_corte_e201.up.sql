-- multientidad: una-vez
/* Retiro del corte contable E2-01: CooperativaDB. Los saldos de apertura y las
   reclasificaciones se registran como asientos normales del libro.
   1. Archiva las filas de cada tabla del esquema E201 en Contabilidad.EvidenciaCorteE201
      (una fila por tabla con datos: JSON, filas y SHA-256; no se puede editar ni borrar).
      Se consulta o exporta con: SELECT Tabla, Filas, Sha256, Contenido
      FROM Contabilidad.EvidenciaCorteE201 (contexto IdEntidad = 1).
   2. Quita la excepcion del corte de los tres disparadores de MovimientosContables; las
      demas reglas quedan igual.
   3. Borra el esquema E201, sus roles y las llaves simples que solo servian a sus FK.
      Borra tambien el usuario de base del servicio de corte (miembro de
      E201_ServicioWorkOS o llamado E201_*) si no es dueno de nada ni tiene otro rol o
      permiso ajeno al corte, y lo informa. El login del servidor no se toca.
   No escribe en AsientoContable, MovimientosContables ni CuentasContables, y lo comprueba.
   Repetible. Reversion: .down.sql (solo estructura). */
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
    THROW 57971, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;
-- E201 era de la cooperativa 1: sin su contexto no se ven sus saldos ni su evidencia
IF SESSION_CONTEXT(N'IdEntidad') IS NULL
    EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1;
IF CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')) <> 1
    THROW 57972, N'Ejecute esta migracion con el contexto de la cooperativa 1.', 1;

BEGIN TRY
BEGIN TRANSACTION;

DECLARE @antes nvarchar(400), @despues nvarchar(400), @sql nvarchar(max);
DECLARE @saldos nvarchar(max) = N'SELECT @s = CONCAT(
    (SELECT CONCAT(COUNT_BIG(*), N''|'', SUM(Saldo), N''|'',
        CHECKSUM_AGG(BINARY_CHECKSUM(IdCuentaContable, Saldo)))
     FROM Contabilidad.CuentasContables WITH (HOLDLOCK)), N''/'',
    (SELECT CONCAT(COUNT_BIG(*), N''|'', SUM(Monto), N''|'',
        CHECKSUM_AGG(BINARY_CHECKSUM(IdMovimientoContable, IdAsientoContable,
            IdCuentaContable, TipoMovimiento, Monto)))
     FROM Contabilidad.MovimientosContables WITH (HOLDLOCK)));';
EXEC sys.sp_executesql @saldos, N'@s nvarchar(400) OUTPUT', @s = @antes OUTPUT;

IF OBJECT_ID(N'Contabilidad.EvidenciaCorteE201', N'U') IS NULL AND SCHEMA_ID(N'E201') IS NOT NULL
BEGIN
    CREATE TABLE Contabilidad.EvidenciaCorteE201 (
        IdEntidad smallint NOT NULL CONSTRAINT DF_EvidenciaCorteE201_IdEntidad
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        Tabla nvarchar(128) NOT NULL,
        Sha256 binary(32) NOT NULL,
        Filas int NOT NULL,
        Contenido nvarchar(max) NOT NULL
            CONSTRAINT CK_EvidenciaCorteE201_Json CHECK (ISJSON(Contenido) = 1),
        FechaArchivoUTC datetime2(0) NOT NULL
            CONSTRAINT DF_EvidenciaCorteE201_Fecha DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_EvidenciaCorteE201 PRIMARY KEY (IdEntidad, Tabla, Sha256)
    );
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Propia',
        @level0type = N'SCHEMA', @level0name = N'Contabilidad',
        @level1type = N'TABLE', @level1name = N'EvidenciaCorteE201';
    EXEC(N'CREATE TRIGGER Contabilidad.trg_EvidenciaCorteE201_Inmutable
ON Contabilidad.EvidenciaCorteE201 INSTEAD OF UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted)
        THROW 57973, N''La evidencia del corte E2-01 no se edita ni se borra.'', 1;
END;');
    DENY INSERT, UPDATE, DELETE ON Contabilidad.EvidenciaCorteE201 TO public;
END;

IF SCHEMA_ID(N'E201') IS NOT NULL
BEGIN
    DECLARE @tabla sysname, @json nvarchar(max), @filas int, @hash binary(32);
    DECLARE tablas CURSOR LOCAL STATIC FOR
        SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID(N'E201') ORDER BY name;
    OPEN tablas;
    FETCH NEXT FROM tablas INTO @tabla;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        SET @sql = N'SELECT @f = COUNT(*) FROM E201.' + QUOTENAME(@tabla)
            + N' WITH (TABLOCKX, HOLDLOCK);
            SET @j = (SELECT * FROM E201.' + QUOTENAME(@tabla)
            + N' FOR JSON PATH, INCLUDE_NULL_VALUES);';
        EXEC sys.sp_executesql @sql, N'@f int OUTPUT, @j nvarchar(max) OUTPUT',
            @f = @filas OUTPUT, @j = @json OUTPUT;
        IF @filas > 0
        BEGIN
            IF @json IS NULL OR (SELECT COUNT(*) FROM OPENJSON(@json)) <> @filas
                THROW 57974, N'La evidencia de una tabla E201 no quedo completa.', 1;
            SET @hash = HASHBYTES('SHA2_256', @json);
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.EvidenciaCorteE201
                           WHERE IdEntidad = 1 AND Tabla = @tabla AND Sha256 = @hash)
                EXEC sys.sp_executesql N'INSERT INTO Contabilidad.EvidenciaCorteE201
                    (IdEntidad, Tabla, Sha256, Filas, Contenido) VALUES (1, @t, @h, @f, @j);',
                    N'@t sysname, @h binary(32), @f int, @j nvarchar(max)',
                    @t = @tabla, @h = @hash, @f = @filas, @j = @json;
        END;
        FETCH NEXT FROM tablas INTO @tabla;
    END;
    CLOSE tablas;
    DEALLOCATE tablas;
END;

-- La politica se agrega despues de archivar; una base sin la fase 4 la recibe con ella
IF OBJECT_ID(N'Contabilidad.EvidenciaCorteE201', N'U') IS NOT NULL
    AND OBJECT_ID(N'Aislamiento.Entidad_Contabilidad') IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM sys.security_predicates
                    WHERE target_object_id = OBJECT_ID(N'Contabilidad.EvidenciaCorteE201'))
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Contabilidad.EvidenciaCorteE201,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Contabilidad.EvidenciaCorteE201;');

-- Disparadores sin la excepcion del corte, antes de borrar la funcion
EXEC(N'CREATE OR ALTER TRIGGER Contabilidad.trg_MovimientosContables_NivelE201
ON Contabilidad.MovimientosContables AFTER INSERT AS
BEGIN
 SET NOCOUNT ON;
 /* E3-05 (D-17): el CUC exige registrar hasta 6 dígitos y deja libres los auxiliares; se
    registra en la cuenta del último nivel de su rama (sin hijas), tenga 4, 6 u 8 dígitos. */
 IF EXISTS(SELECT 1 FROM inserted i JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=i.IdCuentaContable
 WHERE EXISTS(SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=c.IdCuentaContable))
  THROW 56311,N''Movimientos ordinarios solo en cuentas del último nivel (sin cuentas hijas).'',1;
 IF EXISTS(SELECT 1 FROM inserted i
 JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=i.IdCuentaContable
 JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=i.IdAsientoContable
 JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=a.IdTipoAsiento
 WHERE c.SoloAutomatica=1 AND t.EsManual=1)
  THROW 56312,N''Cuenta solo automatica: no admite asientos manuales.'',1;
END;');
EXEC(N'CREATE OR ALTER TRIGGER Contabilidad.trg_MovimientosContables_CuentaImputable
        ON Contabilidad.MovimientosContables
        AFTER INSERT
        AS
        BEGIN
            SET NOCOUNT ON;
            /* CO-04: solo cuentas imputables y activas */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
                       WHERE c.Estado = 0 OR c.EsImputable = 0)
                THROW 56008, N''Solo se puede registrar movimientos en cuentas contables imputables y activas.'', 1;
            /* CO-02: no se agregan líneas a un asiento contabilizado, reversado o anulado */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = i.IdAsientoContable
                       WHERE a.Estado IN (''CONTABILIZADO'',''REVERSADO'',''ANULADO''))
                THROW 56009, N''No se pueden agregar líneas a un asiento contabilizado, reversado o anulado.'', 1;
            /* T-07: una consulta no genera líneas contables (si tiene costo, se contabiliza su Cobro_Comision) */
            IF EXISTS (SELECT 1 FROM inserted i
                       JOIN Transacciones.Transaccion t ON t.IdTransaccion = i.IdTransaccion
                       JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
                       WHERE tt.AfectaSaldo = 0)
                THROW 56012, N''T-07: una consulta no genera asientos. Si tiene costo, se contabiliza la transacción Cobro_Comision.'', 1;
        END;');
EXEC(N'/* E2-01. Account 59 requires an authorized fiscal-close producer. */
CREATE OR ALTER TRIGGER Contabilidad.trg_MovimientosContables_CierreEjercicio
ON Contabilidad.MovimientosContables AFTER INSERT, UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE c.CodigoCuenta = ''59''
    )
        THROW 56327, N''Cuenta reservada para el cierre autorizado del ejercicio.'', 1;

    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
        WHERE LEN(c.CodigoCuenta) NOT IN (4, 6, 8, 10)
    )
        THROW 56328, N''Nivel no habilitado para imputación contable.'', 1;

    -- Las guardas de imputación existentes se ejecutan en INSERT. Un UPDATE
    -- también debe respetar la cuenta de destino y los asientos cerrados.
    IF EXISTS (SELECT 1 FROM deleted)
    BEGIN
        IF EXISTS (
            SELECT 1
            FROM Contabilidad.AsientoContable a
            WHERE a.Estado IN (''CONTABILIZADO'', ''REVERSADO'', ''ANULADO'')
              AND (EXISTS (SELECT 1 FROM deleted d WHERE d.IdAsientoContable = a.IdAsientoContable)
                OR EXISTS (SELECT 1 FROM inserted i WHERE i.IdAsientoContable = a.IdAsientoContable))
        )
            THROW 56009, N''No se pueden modificar líneas de un asiento contabilizado, reversado o anulado.'', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            WHERE c.Estado = 0 OR c.EsImputable = 0 OR EXISTS (
                    SELECT 1 FROM Contabilidad.CuentasContables h
                    WHERE h.IdCuentaSuperior = c.IdCuentaContable
            )
        )
            THROW 56008, N''Solo se puede registrar movimientos en cuentas terminales, imputables y activas.'', 1;

        IF EXISTS (
            SELECT 1
            FROM inserted i
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable = i.IdCuentaContable
            JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = i.IdAsientoContable
            JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = a.IdTipoAsiento
            WHERE c.SoloAutomatica = 1 AND t.EsManual = 1
        )
            THROW 56312, N''Cuenta solo automática: no admite asientos manuales.'', 1;
    END;
END;');

IF SCHEMA_ID(N'E201') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.sql_expression_dependencies AS d
               JOIN sys.objects AS o ON o.object_id = d.referencing_id
               WHERE d.referenced_schema_name = N'E201' AND o.schema_id <> SCHEMA_ID(N'E201'))
        THROW 57975, N'Quedan modulos fuera de E201 que lo usan: revisar antes de borrar.', 1;

    -- Usuarios dedicados al corte: se eligen antes de vaciar los roles
    DECLARE @usuarios nvarchar(max), @nombres nvarchar(2000);
    SELECT @usuarios = STRING_AGG(CONVERT(nvarchar(max), N'DROP USER ' + QUOTENAME(u.name) + N';'), N''),
           @nombres = STRING_AGG(CONVERT(nvarchar(max), u.name), N', ')
    FROM sys.database_principals AS u
    WHERE u.type <> 'R' AND u.principal_id > 4
      AND (u.name LIKE N'E201[_]%' OR EXISTS (SELECT 1 FROM sys.database_role_members AS m
               WHERE m.member_principal_id = u.principal_id
                 AND m.role_principal_id = DATABASE_PRINCIPAL_ID(N'E201_ServicioWorkOS')))
      AND NOT EXISTS (SELECT 1 FROM sys.database_role_members AS m
               JOIN sys.database_principals AS r ON r.principal_id = m.role_principal_id
               WHERE m.member_principal_id = u.principal_id AND r.name NOT LIKE N'E201[_]%')
      AND NOT EXISTS (SELECT 1 FROM sys.schemas AS s WHERE s.principal_id = u.principal_id)
      AND NOT EXISTS (SELECT 1 FROM sys.objects AS o WHERE o.principal_id = u.principal_id)
      AND NOT EXISTS (SELECT 1 FROM sys.database_principals AS o
               WHERE o.owning_principal_id = u.principal_id)
      AND NOT EXISTS (SELECT 1 FROM sys.database_permissions AS p
               WHERE p.grantee_principal_id = u.principal_id AND p.state IN ('G', 'W')
                 AND p.permission_name <> N'CONNECT'
                 AND NOT (p.class = 3 AND p.major_id = SCHEMA_ID(N'E201'))
                 AND NOT (p.class = 1 AND (OBJECT_SCHEMA_NAME(p.major_id) = N'E201'
                     OR p.major_id = OBJECT_ID(N'Contabilidad.usp_GenerarNumeroAsiento'))));

    -- Roles (con ellos se van sus permisos), llaves foraneas, modulos, tablas y esquema
    SET @sql = (SELECT STRING_AGG(CONVERT(nvarchar(max), s.orden), N'') WITHIN GROUP (ORDER BY s.paso)
        FROM (
            SELECT 1 AS paso, N'ALTER ROLE ' + QUOTENAME(r.name) + N' DROP MEMBER '
                + QUOTENAME(m.name) + N';' AS orden
            FROM sys.database_role_members AS rm
            JOIN sys.database_principals AS r ON r.principal_id = rm.role_principal_id
            JOIN sys.database_principals AS m ON m.principal_id = rm.member_principal_id
            WHERE r.type = 'R' AND r.name LIKE N'E201[_]%'
            UNION ALL
            SELECT 2, N'DROP ROLE ' + QUOTENAME(name) + N';'
            FROM sys.database_principals WHERE type = 'R' AND name LIKE N'E201[_]%'
            UNION ALL
            SELECT 3, N'ALTER TABLE E201.' + QUOTENAME(OBJECT_NAME(parent_object_id))
                + N' DROP CONSTRAINT ' + QUOTENAME(name) + N';'
            FROM sys.foreign_keys WHERE schema_id = SCHEMA_ID(N'E201')
            UNION ALL
            SELECT CASE WHEN type = 'P' THEN 4 WHEN type = 'V' THEN 5 WHEN type = 'U' THEN 7 ELSE 6 END,
                N'DROP ' + CASE WHEN type = 'P' THEN N'PROCEDURE' WHEN type = 'V' THEN N'VIEW'
                    WHEN type = 'U' THEN N'TABLE' ELSE N'FUNCTION' END
                + N' E201.' + QUOTENAME(name) + N';'
            FROM sys.objects
            WHERE schema_id = SCHEMA_ID(N'E201') AND type IN ('P', 'V', 'FN', 'IF', 'TF', 'U')
        ) AS s);
    EXEC sys.sp_executesql @sql;
    DROP SCHEMA E201;
    IF @usuarios IS NOT NULL
    BEGIN
        EXEC sys.sp_executesql @usuarios;
        PRINT N'Usuarios del servicio de corte borrados: ' + @nombres;
    END;
END;

-- Llaves simples que la fase 3 dejo solo para las FK de E201
SET @sql = (SELECT STRING_AGG(CONVERT(nvarchar(max), N'ALTER TABLE Contabilidad.'
        + QUOTENAME(OBJECT_NAME(k.parent_object_id)) + N' DROP CONSTRAINT ' + QUOTENAME(k.name) + N';'), N'')
    FROM sys.key_constraints AS k
    WHERE k.name IN (N'UQ_AsientoContable_IdAsientoContable_Global',
                     N'UQ_CuentasContables_IdCuentaContable_Global')
      AND k.schema_id = SCHEMA_ID(N'Contabilidad')
      AND NOT EXISTS (SELECT 1 FROM sys.foreign_keys AS f
                      WHERE f.referenced_object_id = k.parent_object_id
                        AND f.key_index_id = k.unique_index_id));
IF @sql IS NOT NULL EXEC sys.sp_executesql @sql;

EXEC sys.sp_executesql @saldos, N'@s nvarchar(400) OUTPUT', @s = @despues OUTPUT;
IF @antes <> @despues
    THROW 57976, N'Los saldos o movimientos cambiaron durante el retiro del corte.', 1;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
