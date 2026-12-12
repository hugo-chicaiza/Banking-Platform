/* E7-03 / E7-04 · ¿Sirve una agencia como piloto de depósito y retiro? SOLO LECTURA.
   Parte 1 en CooperativaDB; parte 2 (comentada) en SeguridadDB, por separado.
   Complementa semaforo_habilitacion.sql, que revisa los requisitos globales. No modifica
   datos: solo usa variables de tabla. Cambie @Agencia si el piloto es otra agencia. */
SET NOCOUNT ON;
DECLARE @Agencia char(3) = '001';
DECLARE @Hoy date = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time');
DECLARE @r TABLE (Orden int, Requisito nvarchar(120), Estado varchar(10), Detalle nvarchar(400));

-- 1. Agencia activa con país activo (el backend resuelve el país Agencia → Ciudad → País).
INSERT @r
SELECT 1, N'Agencia activa con país activo',
       CASE WHEN a.Estado = 'A' AND p.Estado = 'A' THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(N'Agencia ', COALESCE(a.Estado, N'inexistente'), N'; país ',
              COALESCE(p.CodigoPais, N'—'), N' ', COALESCE(p.Estado, N'—'))
FROM (SELECT @Agencia AS Id) x
LEFT JOIN Organizacion.Agencia a ON a.IdAgencia = x.Id
LEFT JOIN Catalogo.Ciudad ci ON ci.IdCiudad = a.IdCiudad
LEFT JOIN Catalogo.Paises p ON p.CodigoPais = ci.CodigoPais;

-- 2. Cajas físicas activas de la agencia (el semáforo usa Estado = 1).
INSERT @r
SELECT 2, N'Cajas físicas activas',
       CASE WHEN COUNT(*) > 0 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(COUNT(*), N' caja(s) activa(s); sin máximo de efectivo: ',
              SUM(CASE WHEN LimiteEfectivoCaja IS NULL THEN 1 ELSE 0 END))
FROM Caja.CajaFisica WHERE IdAgencia = @Agencia AND Estado = 1;

-- 3. Bóveda activa con saldo: la dotación de la caja sale de la bóveda de la agencia.
INSERT @r
SELECT 3, N'Bóveda activa con saldo para dotar cajas',
       CASE WHEN SUM(CASE WHEN SaldoActual > 0 THEN 1 ELSE 0 END) > 0 THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(COUNT(*), N' bóveda(s) activa(s); saldo total ', COALESCE(SUM(SaldoActual), 0))
FROM Boveda.Boveda WHERE IdAgencia = @Agencia AND Estado = 'A';

-- 4. Banderas: valor vigente que rige en la agencia (el de la agencia prevalece).
INSERT @r
SELECT 4, CONCAT(b.Clave, N' en la agencia'),
       'INFO',
       CONCAT(COALESCE(v.Valor, N'sin valor vigente (la operación responde 404)'),
              CASE WHEN v.IdAgencia IS NULL AND v.Valor IS NOT NULL THEN N' (institucional)'
                   WHEN v.Valor IS NOT NULL THEN N' (agencia)' ELSE N'' END,
              N'; admite agencia: ', CASE WHEN d.AdmiteAgencia = 1 THEN N'sí' ELSE N'no' END)
FROM (VALUES ('FUNCION_CAJA_DEPOSITO'), ('FUNCION_CAJA_RETIRO')) b (Clave)
LEFT JOIN Parametros.Parametro d ON d.Clave = b.Clave
OUTER APPLY (
    SELECT TOP (1) pv.Valor, pv.IdAgencia
    FROM Parametros.ParametroValor pv
    WHERE pv.IdParametro = d.IdParametro AND pv.Estado = 'A' AND pv.VigenciaDesde <= @Hoy
      AND (pv.VigenciaHasta IS NULL OR pv.VigenciaHasta >= @Hoy)
      AND (pv.IdAgencia = @Agencia OR pv.IdAgencia IS NULL)
    ORDER BY CASE WHEN pv.IdAgencia IS NULL THEN 1 ELSE 0 END, pv.VigenciaDesde DESC) v;

-- 5. Día contable al que irían las operaciones de ahora, con la regla del backend
--    (Contabilidad.fn_IdFechaContable: después de la hora de corte, en fin de semana o en
--    feriado, la operación pasa al siguiente día contable). Ese día debe pertenecer a un
--    período ABIERTO y no tener cierre diario EN_CIERRE ni CERRADO.
DECLARE @Ahora datetime2 = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time' AS datetime2);
DECLARE @IdFecha int = Contabilidad.fn_IdFechaContable(@Ahora);
INSERT @r
SELECT 5, N'Día contable que recibe las operaciones de ahora',
       CASE WHEN f.IdFechaContable IS NOT NULL AND f.EsDiaContable = 1
                 AND pc.Estado = 'ABIERTO' AND cd.Estado IS NULL THEN 'LISTO' ELSE 'REVISAR' END,
       CONCAT(N'Ahora: ', CONVERT(nvarchar(16), @Ahora, 120),
              N'; día contable: ', COALESCE(CONVERT(nvarchar(10), f.Fecha, 120), N'sin calendario'),
              CASE WHEN f.Fecha > CAST(@Ahora AS date) THEN N' (siguiente día hábil)' ELSE N'' END,
              N'; período: ', COALESCE(pc.Estado, N'sin fila'),
              N'; cierre diario: ', COALESCE(cd.Estado, N'ninguno'))
FROM (SELECT @IdFecha AS Id) x
LEFT JOIN Contabilidad.FechaContable f ON f.IdFechaContable = x.Id
LEFT JOIN Contabilidad.PeriodoContable pc ON pc.Anio = YEAR(f.Fecha) AND pc.Mes = MONTH(f.Fecha)
LEFT JOIN Contabilidad.CierreDiario cd ON cd.IdFechaContable = f.IdFechaContable;

SELECT DB_NAME() AS Base, @Agencia AS Agencia, @Hoy AS FechaEcuador,
       Requisito, Estado, Detalle
FROM @r ORDER BY Orden;

/* Parte 2 · SeguridadDB (ejecutar por separado): personas asignadas a la agencia.
   RolesWorkOS es la última copia de los roles de WorkOS, guardada al iniciar sesión.
   Para el piloto hacen falta al menos un CAJERO y, si una operación supera el monto
   de autorización (E7-06), otra persona con permiso de aprobar.
DECLARE @Agencia char(3) = '001';
SELECT u.UsuarioID, u.Estado, ua.Activo AS AsignacionActiva, u.RolesWorkOS, u.UltimoAcceso
FROM Organizacion.UsuarioAgencia ua
JOIN Organizacion.Usuarios u ON u.UsuarioID = ua.UsuarioID
WHERE ua.IdAgencia = @Agencia
ORDER BY u.RolesWorkOS, u.UsuarioID;
*/
