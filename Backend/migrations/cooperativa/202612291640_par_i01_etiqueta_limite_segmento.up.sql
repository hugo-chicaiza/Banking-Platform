-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57973, N'Confirme CooperativaDB como destino.', 1;

DECLARE @tabla int = OBJECT_ID(N'Organizacion.LimiteSegmento', N'U');
IF @tabla IS NULL OR COL_LENGTH(N'Organizacion.LimiteSegmento', N'IdEntidad') IS NOT NULL
    OR EXISTS (SELECT 1 FROM sys.security_predicates WHERE target_object_id=@tabla)
    THROW 57973, N'El esquema del catalogo comun de segmentos no coincide con PAR-I01.', 1;

DECLARE @grupo nvarchar(20);
DECLARE @comun nvarchar(20) = N'Com' + NCHAR(250) + N'n';
DECLARE @malCodificado nvarchar(20) = N'Com' + NCHAR(195) + NCHAR(186) + N'n';
BEGIN TRY
    BEGIN TRANSACTION;
    SELECT @grupo=CONVERT(nvarchar(20),value)
    FROM sys.extended_properties
    WHERE class=1 AND major_id=@tabla AND minor_id=0 AND name=N'multientidad';

    IF @grupo IS NULL OR @grupo COLLATE Latin1_General_100_BIN2 NOT IN (@comun,@malCodificado)
        THROW 57973, N'La clasificacion actual no coincide con una variante conocida de PAR-I01.', 1;
    IF @grupo COLLATE Latin1_General_100_BIN2 = @malCodificado
        EXEC sys.sp_updateextendedproperty @name=N'multientidad', @value=@comun,
            @level0type=N'SCHEMA', @level0name=N'Organizacion',
            @level1type=N'TABLE', @level1name=N'LimiteSegmento';
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
