-- multientidad: una-vez
/* PAR-I03.1 (#866): la marca par_i03_ampliada pasa de UQ_Feriado_Nombre_Desde a la tabla.
   scripts/multientidad_fase3.py no genera nada si una clave o un índice de una tabla propia
   lleva propiedades extendidas, porque se perderían al rehacerlo.
   Ver docs/PAR-I03-calendario-reglas-series.md. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET LOCK_TIMEOUT 10000;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58450, N'Confirme la base destino de PAR-I03.', 1;
IF OBJECT_ID(N'Contabilidad.Feriado', N'U') IS NULL
    THROW 58451, N'No existe Contabilidad.Feriado.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    -- La marca cuelga de la restricción (clase 1) o del índice (clase 7)
    DECLARE @tipo varchar(128) = (
        SELECT CASE p.class WHEN 1 THEN 'CONSTRAINT' ELSE 'INDEX' END
        FROM sys.indexes AS i
        LEFT JOIN sys.key_constraints AS k
            ON k.parent_object_id = i.object_id AND k.unique_index_id = i.index_id
        JOIN sys.extended_properties AS p
            ON p.name = N'par_i03_ampliada'
           AND ((p.class = 1 AND p.major_id = k.object_id)
             OR (p.class = 7 AND p.major_id = i.object_id AND p.minor_id = i.index_id))
        WHERE i.object_id = OBJECT_ID(N'Contabilidad.Feriado')
          AND i.name = N'UQ_Feriado_Nombre_Desde');

    IF @tipo IS NOT NULL
    BEGIN
        EXEC sys.sp_dropextendedproperty @name = N'par_i03_ampliada',
            @level0type = N'SCHEMA', @level0name = N'Contabilidad',
            @level1type = N'TABLE', @level1name = N'Feriado',
            @level2type = @tipo, @level2name = N'UQ_Feriado_Nombre_Desde';
        EXEC sys.sp_addextendedproperty @name = N'par_i03_ampliada', @value = 1,
            @level0type = N'SCHEMA', @level0name = N'Contabilidad',
            @level1type = N'TABLE', @level1name = N'Feriado';
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
