SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57621,'Confirme la base Cooperativa.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 IF OBJECT_ID(N'Credito.SituacionFinanciera',N'U') IS NULL
    OR OBJECT_ID(N'Parametros.ParametroValor',N'U') IS NULL
    THROW 57621,'Faltan SituacionFinanciera o ParametroValor.',1;
 IF COL_LENGTH(N'Credito.SituacionFinanciera',N'VigenteHasta') IS NULL
 BEGIN
    ALTER TABLE Credito.SituacionFinanciera ADD VigenteHasta date NULL;
    EXEC(N'UPDATE Credito.SituacionFinanciera
       SET VigenteHasta=DATEADD(month,6,CONVERT(date,FechaDeclaracion));
       ALTER TABLE Credito.SituacionFinanciera ALTER COLUMN VigenteHasta date NOT NULL;');
 END;
 IF COL_LENGTH(N'Credito.SituacionFinanciera',N'CapacidadPago') IS NULL
    ALTER TABLE Credito.SituacionFinanciera
        ADD CapacidadPago AS (IngresoMensual-GastoMensual-CuotaDeudaExterna) PERSISTED;
 IF COL_LENGTH(N'Credito.SituacionFinanciera',N'IdPeticion') IS NULL
    ALTER TABLE Credito.SituacionFinanciera ADD IdPeticion uniqueidentifier NULL;
 IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.SituacionFinanciera')
    AND name='UX_SituacionFinanciera_Peticion')
    EXEC(N'CREATE UNIQUE INDEX UX_SituacionFinanciera_Peticion
       ON Credito.SituacionFinanciera(IdCliente,IdPeticion) WHERE IdPeticion IS NOT NULL;');
 DECLARE @id int;
 SELECT @id=IdParametro FROM Parametros.Parametro WITH (UPDLOCK,HOLDLOCK)
 WHERE Clave='CRE_SITUACION_VIGENCIA_MESES';
 IF @id IS NULL
 BEGIN
    INSERT Parametros.Parametro
      (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible,AdmiteAgencia)
    VALUES ('CRE_SITUACION_VIGENCIA_MESES','Creditos',N'Vigencia de la declaracion financiera',
            'Entero','meses',1,120,0,0);
    SET @id=CONVERT(int,SCOPE_IDENTITY());
 END;
 IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WHERE IdParametro=@id
    AND TipoDato='Entero' AND AdmiteAgencia=0)
    THROW 57621,'La definicion existente de la vigencia es incompatible.',1;
 IF NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor WITH (UPDLOCK,HOLDLOCK) WHERE IdParametro=@id)
    INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde,CreadoPor)
    VALUES (@id,'6','19000101',NULL);
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
