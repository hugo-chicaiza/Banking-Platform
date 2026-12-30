-- multientidad: por-entidad
/* #931 · Enlaza a cada garante externo con su ficha cuando esa persona ya es cliente de la misma
   entidad. Sigue siendo externo y conserva su consentimiento: cambia el vínculo, no la finalidad.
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
UPDATE g SET IdCliente = c.IdCliente
FROM Credito.Garante AS g
JOIN Clientes.ClienteDocumento AS d
    ON d.IdEntidad = g.IdEntidad AND d.Numero = UPPER(TRIM(g.Identificacion))
    AND d.TipoDocumento IN ('CED', 'RUC') AND d.Estado <> 'ANULADO'
    -- Los garantes antiguos no guardan el tipo de documento
    AND d.TipoDocumento = COALESCE(g.CodigoTipoDocumento, d.TipoDocumento)
JOIN Clientes.Cliente AS c
    ON c.IdCliente = d.IdCliente AND c.IdEntidad = d.IdEntidad
    AND c.TipoCliente = 'Natural' AND c.Estado <> 'Eliminado'
WHERE g.IdEntidad = @entidad AND g.EsExterno = 1 AND g.IdCliente IS NULL
  -- Mismo documento con otro nacimiento lo resuelve una persona
  AND (g.FechaNacimiento IS NULL OR c.FechaNacimiento IS NULL
       OR g.FechaNacimiento = c.FechaNacimiento);
