-- CooperativaDB. Inspección de metadatos, sin leer órdenes ni datos de clientes.
SELECT DB_NAME() AS BaseDestino, c.name AS Columna,
       TYPE_NAME(c.user_type_id) AS Tipo, c.is_nullable AS AdmiteNulo
FROM sys.columns c
WHERE c.object_id=OBJECT_ID(N'Catalogo.InstitucionFinanciera', N'U')
  AND c.name IN (N'VigenciaDesde',N'VigenciaHasta')
ORDER BY c.name;

SELECT cc.name AS Restriccion, cc.is_disabled AS Deshabilitada,
       cc.is_not_trusted AS SinValidar
FROM sys.check_constraints cc
WHERE cc.parent_object_id=OBJECT_ID(N'Catalogo.InstitucionFinanciera',N'U')
  AND cc.name=N'CK_InstitucionFinanciera_Vigencia';
