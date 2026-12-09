/* CooperativaDB · solo lectura. Antes y después de 202612081600_e708_diferencia_sin_autorizar. */
SELECT CASE
    WHEN OBJECT_ID(N'Caja.CK_CuadreCaja_AutorizadorDiferencia',N'C') IS NULL
     AND EXISTS (SELECT 1 FROM sys.triggers WHERE name=N'trg_JornadasCaja_DiferenciaAutorizada'
                 AND parent_id=OBJECT_ID(N'Caja.JornadasCaja') AND is_disabled=0) THEN 'OK'
    WHEN OBJECT_ID(N'Caja.CK_CuadreCaja_AutorizadorDiferencia',N'C') IS NOT NULL
     AND OBJECT_ID(N'Caja.trg_JornadasCaja_DiferenciaAutorizada',N'TR') IS NULL THEN 'SIN APLICAR'
    ELSE 'REVISAR' END AS Migracion;

-- Debe ser idéntico antes y después, salvo la operación normal.
SELECT j.Estado AS Jornada,c.EstadoCuadre,
       CASE WHEN c.IdAutorizadoPor IS NULL THEN 0 ELSE 1 END AS Autorizado,COUNT(*) AS Cuadres
FROM Caja.CuadreCaja AS c
JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja=c.IdJornadaCaja
GROUP BY j.Estado,c.EstadoCuadre,CASE WHEN c.IdAutorizadoPor IS NULL THEN 0 ELSE 1 END;

-- Debe ser 0 siempre.
SELECT COUNT(*) AS CerradasSinAutorizar
FROM Caja.CuadreCaja AS c
JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja=c.IdJornadaCaja
WHERE j.Estado='CERRADA' AND c.IdAutorizadoPor IS NULL AND c.EstadoCuadre IN ('FALTANTE','SOBRANTE');
