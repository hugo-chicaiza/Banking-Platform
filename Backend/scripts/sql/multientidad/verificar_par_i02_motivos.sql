-- CooperativaDB. Verificación de metadatos sin leer operaciones.
IF (SELECT COUNT(*) FROM sys.columns
    WHERE object_id IN (OBJECT_ID(N'Catalogo.MotivoBloqueoCuenta',N'U'), OBJECT_ID(N'Catalogo.InterbancariaMotivoRechazo',N'U'))
      AND name IN (N'VigenciaDesde',N'VigenciaHasta')
      AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 4
    THROW 58096, N'Faltan columnas de vigencia de los motivos.', 1;
SELECT DB_NAME() AS BaseDestino, OBJECT_NAME(parent_object_id) AS Catalogo,
       name AS Restriccion, is_disabled AS Deshabilitada, is_not_trusted AS SinValidar
FROM sys.check_constraints
WHERE (parent_object_id=OBJECT_ID(N'Catalogo.MotivoBloqueoCuenta')
       AND name=N'CK_MotivoBloqueoCuenta_Vigencia')
   OR (parent_object_id=OBJECT_ID(N'Catalogo.InterbancariaMotivoRechazo')
       AND name=N'CK_InterbancariaMotivoRechazo_Vigencia');
