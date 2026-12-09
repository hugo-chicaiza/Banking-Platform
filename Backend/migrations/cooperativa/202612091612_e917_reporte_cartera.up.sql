/* E9-17 #424. CRE-01 en el catálogo de Reportes E8-03. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57998,'Confirme la base destino de CRE-01.',1;
IF OBJECT_ID(N'Reportes.Definicion',N'U') IS NULL
    THROW 57998,'Aplique primero el catalogo de reportes E8-03.',1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM Reportes.Definicion WITH(UPDLOCK,HOLDLOCK) WHERE Codigo='CRE-01')
    INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
    VALUES('CRE-01',N'Cartera de créditos',N'Créditos','ASESOR,CONTADOR,AUDITOR,ADMIN',1,50000,'CSV,PDF');
COMMIT TRANSACTION;
