-- multientidad: por-entidad
/* #931 · Enlaza a cada garante externo con su ficha cuando esa persona ya es cliente de la misma
   entidad. Con ficha deja de ser externo (CK_Garante_Origen). Conserva su registro, sus créditos y
   la fecha de su consentimiento: cambia el vínculo, no la finalidad.
   El pasaporte se omite porque el garante no guarda el país que lo emitió. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58440, N'Confirme la base destino de CLI-I02.', 1;
DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
IF @entidad IS NULL
    THROW 58440, N'Falta la entidad de la migracion.', 1;
IF OBJECT_ID(N'Clientes.PersonaFusion', N'U') IS NULL
    THROW 58441, N'Aplique antes 202612301300_cli_i02_identidad_fusiones.', 1;
UPDATE g SET IdCliente = f.IdCliente, EsExterno = 0
FROM Credito.Garante AS g
CROSS APPLY (SELECT UPPER(TRIM(g.Identificacion)) AS Numero) AS n
CROSS APPLY (
    SELECT TOP (1) c.IdCliente, c.FechaNacimiento
    FROM Clientes.ClienteDocumento AS d
    JOIN Clientes.Cliente AS c
        ON c.IdCliente = d.IdCliente AND c.IdEntidad = d.IdEntidad
        AND c.TipoCliente = 'Natural' AND c.Estado <> 'Eliminado'
    WHERE d.IdEntidad = g.IdEntidad AND d.Estado <> 'ANULADO'
      AND d.TipoDocumento IN ('CED', 'RUC')
      -- Los garantes antiguos no guardan el tipo de documento
      AND COALESCE(g.CodigoTipoDocumento, d.TipoDocumento) IN ('CED', 'RUC')
      -- Cedula y RUC «cedula + 001» son la misma persona
      AND (d.Numero = n.Numero
           OR d.TipoDocumento = 'RUC' AND d.Numero = n.Numero + '001'
           OR d.TipoDocumento = 'CED' AND d.Numero + '001' = n.Numero)
    ORDER BY CASE WHEN d.Numero = n.Numero THEN 0 ELSE 1 END, c.IdCliente
) AS f
WHERE g.IdEntidad = @entidad AND g.EsExterno = 1 AND g.IdCliente IS NULL
  -- Mismo documento con otro nacimiento lo resuelve una persona
  AND (g.FechaNacimiento IS NULL OR f.FechaNacimiento IS NULL
       OR g.FechaNacimiento = f.FechaNacimiento);
