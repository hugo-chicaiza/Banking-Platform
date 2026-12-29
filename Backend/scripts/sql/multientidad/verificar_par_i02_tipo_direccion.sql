/* Verificación de solo lectura de las vigencias de tipos de dirección. */
SET NOCOUNT ON;
IF (SELECT COUNT(*) FROM sys.columns
    WHERE object_id=OBJECT_ID(N'Catalogo.TipoDireccion',N'U')
      AND name IN (N'VigenciaDesde',N'VigenciaHasta')
      AND system_type_id=TYPE_ID(N'date') AND is_nullable=1) <> 2
    THROW 57971, N'Faltan las dos columnas date anulables de TipoDireccion.', 1;
IF NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE parent_object_id=OBJECT_ID(N'Catalogo.TipoDireccion',N'U')
      AND name=N'CK_TipoDireccion_Vigencia' AND is_not_trusted=0 AND is_disabled=0
)
    THROW 57971, N'La restricción de fechas no se encuentra activa y comprobada.', 1;

DECLARE @hoy date=CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
SELECT DB_NAME() AS BaseDatos,@hoy AS FechaEcuador,Codigo,Estado,VigenciaDesde,VigenciaHasta,
       CASE WHEN Estado<>'A' THEN N'INACTIVO'
            WHEN VigenciaDesde > @hoy THEN N'FUTURO'
            WHEN VigenciaHasta < @hoy THEN N'VENCIDO'
            ELSE N'SELECCIONABLE' END AS Seleccion
FROM Catalogo.TipoDireccion ORDER BY Codigo;
