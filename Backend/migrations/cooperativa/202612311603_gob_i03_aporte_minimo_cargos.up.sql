-- multientidad: una-vez
/* GOB-I03 (#1028) · Aporte mínimo para ocupar un cargo de elección. Nace sin valor: no se
   exige hasta que cada entidad programe el suyo, con su vigencia y su aprobación. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57990, N'Confirme la base destino de GOB-I03.', 1;
INSERT Parametros.Parametro
    (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, ValorMaximo, EsSensible)
SELECT 'GOB_APORTE_MINIMO_CARGOS', 'Organizacion',
       N'Aportes que debe tener el cliente para ser representante o vocal de un consejo',
       'Decimal', 'USD', 0, NULL, 1
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK)
                  WHERE Clave = 'GOB_APORTE_MINIMO_CARGOS');
