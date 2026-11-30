IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57190, 'Falta confirmar la base destino.', 1;
GO
IF EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE EstadoDia <> 'ABIERTO')
    THROW 57190, 'El calendario contiene cierres; se conserva su historial.', 1;
GO
ALTER TABLE Contabilidad.FechaContable DROP CONSTRAINT CK_FechaContable_EstadoDia, DF_FechaContable_EstadoDia;
ALTER TABLE Contabilidad.FechaContable DROP COLUMN EstadoDia, CerradoPor, FechaCierre;
GO
ALTER FUNCTION Contabilidad.fn_IdFechaContable (@FechaHora datetime2)
RETURNS int
AS
BEGIN
    DECLARE @d date = CAST(@FechaHora AS date), @corte time(0), @id int;
    SELECT @corte = HoraCorte FROM Contabilidad.FechaContable WHERE Fecha = @d;
    IF @corte IS NOT NULL AND CAST(@FechaHora AS time(7)) >= @corte
        SET @d = DATEADD(day, 1, @d);
    SELECT TOP (1) @id = IdFechaContable FROM Contabilidad.FechaContable
    WHERE Fecha >= @d AND EsDiaContable = 1 ORDER BY Fecha;
    RETURN @id;
END;
GO
