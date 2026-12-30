-- Verificador de solo lectura de 202612301400_e405_calendario_2027 en CooperativaDB.
-- Sirve antes y después de aplicarla. Cuenta en la entidad de la sesión.
SET NOCOUNT ON;
SELECT d.Anio, COUNT(*) AS Dias, SUM(CONVERT(int, d.EsDiaContable)) AS DiasContables,
       SUM(CONVERT(int, d.EsFeriado)) AS DiasFeriados,
       MIN(d.Fecha) AS Desde, MAX(d.Fecha) AS Hasta,
       CONVERT(varchar(8), MIN(d.HoraCorte)) AS CorteMinimo,
       CONVERT(varchar(8), MAX(d.HoraCorte)) AS CorteMaximo,
       (SELECT COUNT(*) FROM Contabilidad.PeriodoContable AS p WHERE p.Anio = d.Anio) AS Meses,
       (SELECT COUNT(*) FROM Contabilidad.PeriodoContable AS p
        WHERE p.Anio = d.Anio AND p.Estado = 'ABIERTO') AS MesesAbiertos
FROM Contabilidad.FechaContable AS d
GROUP BY d.Anio
ORDER BY d.Anio;

-- Los nacionales comunes, su copia en esta entidad y los días que marca
SELECT n.Nombre, n.FechaDesde, n.FechaHasta, n.FechaOriginal,
       COUNT(DISTINCT f.IdFeriado) AS Copias, COUNT(d.IdFechaContable) AS DiasMarcados
FROM Contabilidad.FeriadoNacional AS n
LEFT JOIN Contabilidad.Feriado AS f ON f.IdFeriadoNacional = n.IdFeriadoNacional
LEFT JOIN Contabilidad.FechaContable AS d ON d.IdFeriado = f.IdFeriado AND d.EsFeriado = 1
WHERE n.FechaHasta >= '20260101'
GROUP BY n.Nombre, n.FechaDesde, n.FechaHasta, n.FechaOriginal
ORDER BY n.FechaDesde;

-- La fecha contable desde el corte del 31 de diciembre de 2026: 2027-01-04
SELECT (SELECT d.Fecha FROM Contabilidad.FechaContable AS d
        WHERE d.IdFechaContable = Contabilidad.fn_IdFechaContable('2026-12-31T18:59:59')) AS AntesDelCorte,
       (SELECT d.Fecha FROM Contabilidad.FechaContable AS d
        WHERE d.IdFechaContable = Contabilidad.fn_IdFechaContable('2026-12-31T19:00:00')) AS DesdeElCorte;
