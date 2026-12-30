-- multientidad: una-vez
/* PAR-I03.1 (#866): devuelve la marca par_i03_ampliada a UQ_Feriado_Nombre_Desde, donde la busca
   la reversión de 202612281800. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58450, N'Confirme la base destino de PAR-I03.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF EXISTS (
        SELECT 1 FROM sys.extended_properties
        WHERE class = 1 AND major_id = OBJECT_ID(N'Contabilidad.Feriado') AND minor_id = 0
          AND name = N'par_i03_ampliada')
    BEGIN
        DECLARE @tipo varchar(128) = (
            SELECT CASE is_unique_constraint WHEN 1 THEN 'CONSTRAINT' ELSE 'INDEX' END
            FROM sys.indexes
            WHERE object_id = OBJECT_ID(N'Contabilidad.Feriado')
              AND name = N'UQ_Feriado_Nombre_Desde');
        IF @tipo IS NULL
            THROW 58451, N'No existe UQ_Feriado_Nombre_Desde.', 1;
        EXEC sys.sp_dropextendedproperty @name = N'par_i03_ampliada',
            @level0type = N'SCHEMA', @level0name = N'Contabilidad',
            @level1type = N'TABLE', @level1name = N'Feriado';
        EXEC sys.sp_addextendedproperty @name = N'par_i03_ampliada', @value = 1,
            @level0type = N'SCHEMA', @level0name = N'Contabilidad',
            @level1type = N'TABLE', @level1name = N'Feriado',
            @level2type = @tipo, @level2name = N'UQ_Feriado_Nombre_Desde';
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
