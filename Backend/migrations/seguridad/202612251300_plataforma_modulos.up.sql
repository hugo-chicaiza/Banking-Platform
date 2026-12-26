/* Modulos contratados por entidad (solo los no base). Registro sin RLS: el administrador de
   plataforma escribe los de otra entidad. La entidad 1 nace con todos, solo al crear la
   tabla: repetir la migracion no devuelve lo retirado despues. */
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
GO

IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;

BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID(N'Organizacion.Entidad', N'U') IS NULL
    THROW 57950, N'Falta la tabla Organizacion.Entidad.', 1;

IF OBJECT_ID(N'Organizacion.EntidadModulo', N'U') IS NULL
BEGIN
    CREATE TABLE Organizacion.EntidadModulo (
        IdEntidad smallint NOT NULL
            CONSTRAINT FK_EntidadModulo_Entidad REFERENCES Organizacion.Entidad (IdEntidad),
        Modulo varchar(30) NOT NULL,
        CONSTRAINT PK_EntidadModulo PRIMARY KEY CLUSTERED (IdEntidad, Modulo)
    );

    EXEC sys.sp_executesql N'
    INSERT Organizacion.EntidadModulo (IdEntidad, Modulo)
    SELECT e.IdEntidad, m.Modulo
    FROM Organizacion.Entidad AS e
    CROSS JOIN (VALUES (''clientes''), (''contabilidad''), (''productos''), (''cuentas''),
                       (''transacciones''), (''boveda''), (''caja''), (''creditos''),
                       (''tarjetas''), (''atm''), (''interbancarias''), (''reportes''))
        AS m(Modulo)
    WHERE e.IdEntidad = 1;';
END;

IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
               AND name = N'multientidad' AND major_id = OBJECT_ID(N'Organizacion.EntidadModulo'))
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = N'Registro de entidades',
        @level0type = N'SCHEMA', @level0name = N'Organizacion',
        @level1type = N'TABLE', @level1name = N'EntidadModulo';

-- Sin el rol de aplicacion (aislamiento aun sin desplegar) no hay nada que conceder
IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
    EXEC sys.sp_executesql N'
    GRANT SELECT, INSERT, DELETE ON OBJECT::Organizacion.EntidadModulo
        TO multientidad_aplicacion;';

INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
FROM (VALUES ('PLATAFORMA_MODULOS_EDITADOS', 'seguridad', 'Sensible', 1))
    AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
WHERE NOT EXISTS (SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
                  WHERE CodigoEvento = e.CodigoEvento);
UPDATE Auditoria.TipoEvento SET Estado = 'A'
WHERE CodigoEvento = 'PLATAFORMA_MODULOS_EDITADOS' AND Estado <> 'A';

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
