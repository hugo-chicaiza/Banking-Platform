SET NOCOUNT ON;
SET XACT_ABORT ON;
IF DB_NAME() <> N'CooperativaDB'
   OR COALESCE(CONVERT(nvarchar(max), SESSION_CONTEXT(N'migration_database')), N'') <> N'CooperativaDB'
    THROW 57811, N'Confirme CooperativaDB antes de configurar el grupo de aportaciones.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @tipo int, @cuentas int, @aportaciones int;
    SELECT @tipo = IdTipoProducto
    FROM ProductosFinancieros.TipoProducto WITH (HOLDLOCK)
    WHERE Codigo = 'CERTIFICADO_APORTACION' AND Estado = 'A';
    IF @tipo IS NULL
        THROW 57811, N'Falta el tipo activo CERTIFICADO_APORTACION.', 1;

    SELECT @cuentas = IdGrupoProducto
    FROM ProductosFinancieros.GrupoProducto WITH (HOLDLOCK)
    WHERE Codigo = 'CTA' AND Naturaleza = 'Cuenta';

    SELECT @aportaciones = IdGrupoProducto
    FROM ProductosFinancieros.GrupoProducto WITH (UPDLOCK, HOLDLOCK)
    WHERE Codigo = 'APO';
    IF @aportaciones IS NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM ProductosFinancieros.GrupoProducto WITH (UPDLOCK, HOLDLOCK)
                   WHERE Nombre = 'Aportaciones')
            THROW 57811, N'Ya existe un grupo Aportaciones con otro código. Revise el catálogo.', 1;
        INSERT ProductosFinancieros.GrupoProducto (Codigo, Nombre, Naturaleza, Orden)
        VALUES ('APO', 'Aportaciones', 'Cuenta', 15);
        SET @aportaciones = CONVERT(int, SCOPE_IDENTITY());
    END;
    IF NOT EXISTS (
        SELECT 1 FROM ProductosFinancieros.GrupoProducto
        WHERE IdGrupoProducto = @aportaciones AND Nombre = 'Aportaciones'
          AND Naturaleza = 'Cuenta' AND Estado = 'A'
    )
        THROW 57811, N'El grupo APO existe con un nombre, naturaleza o estado incompatible.', 1;

    IF EXISTS (
        SELECT 1 FROM ProductosFinancieros.Producto WITH (UPDLOCK, HOLDLOCK)
        WHERE (IdGrupoProducto = @aportaciones AND (IdTipoProducto IS NULL OR IdTipoProducto <> @tipo))
           OR (IdTipoProducto = @tipo AND (
                TipoProducto <> 'Cuenta' OR TipoCuenta IS NOT NULL OR
                (IdGrupoProducto IS NOT NULL AND IdGrupoProducto <> @aportaciones
                    AND (@cuentas IS NULL OR IdGrupoProducto <> @cuentas))))
    )
        THROW 57811, N'Hay productos fuera de la clasificación técnica o del grupo comercial esperado.', 1;

    -- Un vínculo acotado a otro grupo dejaría de ser editable con el nuevo grupo.
    IF EXISTS (
        SELECT 1 FROM ProductosFinancieros.Producto p WITH (HOLDLOCK)
        JOIN ProductosFinancieros.ProductoComision v WITH (HOLDLOCK)
            ON v.IdProducto = p.IdProducto OR EXISTS (
                SELECT 1 FROM ProductosFinancieros.SubProducto s WITH (HOLDLOCK)
                WHERE s.IdSubProducto = v.IdSubProducto AND s.IdProducto = p.IdProducto)
        JOIN Transacciones.Comisiones c WITH (HOLDLOCK) ON c.IdComision = v.IdComision
        WHERE p.IdTipoProducto = @tipo AND v.Estado = 'A' AND c.Estado = 'A'
          AND c.IdGrupoProducto <> @aportaciones
    ) OR EXISTS (
        SELECT 1 FROM ProductosFinancieros.Producto p WITH (HOLDLOCK)
        JOIN ProductosFinancieros.ProductoSeguro v WITH (HOLDLOCK)
            ON v.IdProducto = p.IdProducto OR EXISTS (
                SELECT 1 FROM ProductosFinancieros.SubProducto s WITH (HOLDLOCK)
                WHERE s.IdSubProducto = v.IdSubProducto AND s.IdProducto = p.IdProducto)
        JOIN Credito.Seguro c WITH (HOLDLOCK) ON c.IdSeguro = v.IdSeguro
        WHERE p.IdTipoProducto = @tipo AND v.Estado = 'A' AND c.Estado = 'A'
          AND c.IdGrupoProducto <> @aportaciones
    )
        THROW 57811, N'Revise los vínculos activos de comisiones o seguros limitados a otro grupo.', 1;

    UPDATE ProductosFinancieros.Producto
    SET IdGrupoProducto = @aportaciones
    WHERE IdTipoProducto = @tipo
      AND (IdGrupoProducto IS NULL OR IdGrupoProducto <> @aportaciones);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
