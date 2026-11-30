IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57190, 'Falta confirmar la base destino.', 1;
GO
ALTER TABLE Contabilidad.FechaContable ADD
    EstadoDia varchar(10) NOT NULL CONSTRAINT DF_FechaContable_EstadoDia DEFAULT ('ABIERTO'),
    CerradoPor int NULL,
    FechaCierre datetime2(7) NULL;
GO
ALTER TABLE Contabilidad.FechaContable WITH CHECK ADD CONSTRAINT CK_FechaContable_EstadoDia
    CHECK ((EstadoDia = 'ABIERTO' AND CerradoPor IS NULL AND FechaCierre IS NULL)
        OR (EstadoDia = 'CERRADO' AND CerradoPor IS NOT NULL AND FechaCierre IS NOT NULL));
GO
ALTER FUNCTION Contabilidad.fn_IdFechaContable (@FechaHora datetime2)
RETURNS int
AS
BEGIN
    DECLARE @dia date = CONVERT(date, @FechaHora), @desde date, @destino date;
    DECLARE @corte time(7), @id int;
    SELECT @corte = HoraCorte FROM Contabilidad.FechaContable WHERE Fecha = @dia;
    IF @corte IS NULL RETURN NULL;
    SET @desde = @dia;
    IF CONVERT(time(7), @FechaHora) >= @corte
    BEGIN
        IF @dia = '99991231' RETURN NULL;
        SET @desde = DATEADD(day, 1, @dia);
    END;
    SELECT TOP (1) @id = IdFechaContable, @destino = Fecha
    FROM Contabilidad.FechaContable
    WHERE Fecha >= @desde AND EsDiaContable = 1 ORDER BY Fecha;
    IF @destino IS NULL RETURN NULL;
    IF (SELECT COUNT(*) FROM Contabilidad.FechaContable WHERE Fecha BETWEEN @dia AND @destino)
       <> DATEDIFF(day, @dia, @destino) + 1 RETURN NULL;
    RETURN @id;
END;
GO
