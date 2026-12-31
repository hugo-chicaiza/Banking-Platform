-- multientidad: una-vez
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58115, N'Confirme CooperativaDB como destino.', 1;
IF OBJECT_ID(N'Parametros.CampoAdicional', N'U') IS NULL
    THROW 58115, N'Falta el esquema de personalización PAR-I07.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'Parametros.CK_CampoAdicional_AmbitoEmpresa', N'C') IS NULL
    BEGIN
        ALTER TABLE Parametros.CampoAdicional WITH CHECK ADD
            CONSTRAINT CK_CampoAdicional_AmbitoEmpresa CHECK
                (Ambito IN ('PRODUCTO', 'CLIENTE', 'EMPRESA', 'GARANTIA', 'OFICINA', 'CANAL'));
        ALTER TABLE Parametros.CampoAdicional DROP CONSTRAINT CK_CampoAdicional_Ambito;
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.check_constraints
        WHERE object_id=OBJECT_ID(N'Parametros.CK_CampoAdicional_AmbitoEmpresa', N'C')
          AND parent_object_id=OBJECT_ID(N'Parametros.CampoAdicional', N'U')
          AND is_disabled=0 AND is_not_trusted=0
    ) OR OBJECT_ID(N'Parametros.CK_CampoAdicional_Ambito', N'C') IS NOT NULL
        THROW 58115, N'La restricción de ámbitos no quedó instalada.', 1;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
