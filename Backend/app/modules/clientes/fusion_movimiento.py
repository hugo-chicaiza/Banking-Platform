"""CLI-I02.3 · Pasa a la ficha principal lo que tiene la repetida, en un solo lote.

La base mueve en cadena tarjetas, desembolsos, solicitudes y números anteriores a una
absorción al cambiar el titular de la cuenta o de la declaración financiera (migración
202701011900). Se quedan en la ficha cerrada su historial, sus reportes de buró, sus avisos,
sus certificados emitidos, sus consentimientos y sus evaluaciones de riesgo.
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

_MOVER = text("""
SET NOCOUNT ON;
SET XACT_ABORT ON;
DECLARE @principal int = :principal, @repetida int = :repetida, @fecha date = :fecha,
        @actor int = :actor, @solicitud bigint = :solicitud, @tope int = :tope;
DECLARE @movido TABLE (Tabla varchar(60) NOT NULL, Clave varchar(80) NOT NULL,
                       Accion varchar(12) NOT NULL);

-- 1. Relaciones que se quedan: las que la principal ya tiene vigentes y las que hubo
--    entre las dos fichas, que ahora son la misma persona.
DECLARE @queda TABLE (IdRelacion int NOT NULL PRIMARY KEY, IdVigente int NULL);
INSERT @queda (IdRelacion, IdVigente)
SELECT r.IdRelacion, MIN(p.IdRelacion)
FROM Clientes.ClienteRelacion AS r
JOIN Clientes.ClienteRelacion AS p
  ON p.TipoRelacion = r.TipoRelacion
 AND (p.FechaFin IS NULL OR p.FechaFin >= @fecha)
 AND (r.TipoRelacion <> 'Firmante' OR COALESCE(p.AlcanceFirma, '') = COALESCE(r.AlcanceFirma, ''))
 AND (r.IdCliente = @repetida AND p.IdCliente = @principal
          AND p.IdClienteRelacionado = r.IdClienteRelacionado
      OR r.IdClienteRelacionado = @repetida AND p.IdClienteRelacionado = @principal
          AND p.IdCliente = r.IdCliente)
WHERE (r.IdCliente = @repetida OR r.IdClienteRelacionado = @repetida)
  AND (r.FechaFin IS NULL OR r.FechaFin >= @fecha)
GROUP BY r.IdRelacion;
INSERT @queda (IdRelacion, IdVigente)
SELECT IdRelacion, NULL FROM Clientes.ClienteRelacion
WHERE IdCliente = @repetida AND IdClienteRelacionado = @principal
   OR IdCliente = @principal AND IdClienteRelacionado = @repetida;

-- El contacto confirmado del tutor depende de su correo, y ese correo cambia de ficha.
UPDATE c SET FinalizadoEn = SYSUTCDATETIME(), MotivoFin = 'FICHAS_UNIDAS'
OUTPUT 'Clientes.ContactoTutor', CAST(inserted.IdContacto AS varchar(80)), 'finalizado' INTO @movido
FROM Clientes.ContactoTutor AS c
JOIN Clientes.ClienteRelacion AS r ON r.IdRelacion = c.IdRelacion
WHERE c.FinalizadoEn IS NULL
  AND (r.IdClienteRelacionado = @repetida
       OR EXISTS (SELECT 1 FROM @queda AS q WHERE q.IdRelacion = c.IdRelacion)
       OR c.IdCliente = @repetida AND EXISTS (
            SELECT 1 FROM Clientes.ContactoTutor AS v
            WHERE v.IdCliente = @principal AND v.FinalizadoEn IS NULL));
UPDATE c SET IdCliente = @principal
OUTPUT 'Clientes.ContactoTutor', CAST(inserted.IdContacto AS varchar(80)), 'movido' INTO @movido
FROM Clientes.ContactoTutor AS c
WHERE c.IdCliente = @repetida
  AND NOT EXISTS (SELECT 1 FROM @queda AS q WHERE q.IdRelacion = c.IdRelacion);

UPDATE r SET FechaFin = CASE WHEN r.FechaInicio > @fecha THEN r.FechaInicio ELSE @fecha END,
    TipoRespaldoFin = N'Unión de fichas', RespaldoFin = CONCAT(N'Solicitud ', @solicitud),
    FinalizadoPor = @actor, FinalizadoEn = SYSUTCDATETIME()
OUTPUT 'Clientes.ClienteRelacion', CAST(inserted.IdRelacion AS varchar(80)), 'finalizado' INTO @movido
FROM Clientes.ClienteRelacion AS r
JOIN @queda AS q ON q.IdRelacion = r.IdRelacion
WHERE q.IdVigente IS NOT NULL;
UPDATE r SET
    IdCliente = CASE r.IdCliente WHEN @repetida THEN @principal ELSE r.IdCliente END,
    IdClienteRelacionado = CASE r.IdClienteRelacionado
        WHEN @repetida THEN @principal ELSE r.IdClienteRelacionado END
OUTPUT 'Clientes.ClienteRelacion', CAST(inserted.IdRelacion AS varchar(80)), 'movido' INTO @movido
FROM Clientes.ClienteRelacion AS r
WHERE (r.IdCliente = @repetida OR r.IdClienteRelacionado = @repetida)
  AND NOT EXISTS (SELECT 1 FROM @queda AS q WHERE q.IdRelacion = r.IdRelacion);

-- 2. Representantes de empresas: la clave incluye a la persona, así que la fila y su
--    consentimiento se copian, los autorizados pasan a la copia y se quita la anterior.
DECLARE @versiones TABLE (IdVersion int NOT NULL PRIMARY KEY);
INSERT @versiones (IdVersion)
SELECT r.IdVersion FROM Clientes.RepresentanteEmpresarial AS r
WHERE r.IdRepresentante = @repetida
  AND NOT EXISTS (SELECT 1 FROM Clientes.RepresentanteEmpresarial AS p
                  WHERE p.IdVersion = r.IdVersion AND p.IdRepresentante = @principal);
INSERT Clientes.RepresentanteEmpresarial
    (IdVersion, IdRepresentante, Cargo, Obligatorio, FechaNombramiento, FinPeriodo, TipoRespaldo,
     Respaldo, TipoRespaldoContinuidad, RespaldoContinuidad, IdArchivoSoporte, IdArchivoContinuidad)
OUTPUT 'Clientes.RepresentanteEmpresarial', CAST(inserted.IdVersion AS varchar(80)), 'movido' INTO @movido
SELECT r.IdVersion, @principal, r.Cargo, r.Obligatorio, r.FechaNombramiento, r.FinPeriodo, r.TipoRespaldo,
       r.Respaldo, r.TipoRespaldoContinuidad, r.RespaldoContinuidad, r.IdArchivoSoporte, r.IdArchivoContinuidad
FROM Clientes.RepresentanteEmpresarial AS r
JOIN @versiones AS v ON v.IdVersion = r.IdVersion
WHERE r.IdRepresentante = @repetida;
INSERT Clientes.ConsentimientoEmpresarial
    (IdVersion, IdFirmante, VersionTexto, FechaFirma, TipoRespaldo, Respaldo, VerificadoPor, FechaVerificacion)
SELECT c.IdVersion, @principal, c.VersionTexto, c.FechaFirma, c.TipoRespaldo, c.Respaldo,
       c.VerificadoPor, c.FechaVerificacion
FROM Clientes.ConsentimientoEmpresarial AS c
JOIN @versiones AS v ON v.IdVersion = c.IdVersion
WHERE c.IdFirmante = @repetida;

-- 3. Autorizados en cuentas. Termina el que dejaría al titular como autorizado de su
--    propia cuenta y el que repetiría cuenta y rol; los demás pasan a la principal.
UPDATE a SET FechaFin = CASE WHEN a.FechaInicio > @fecha THEN a.FechaInicio ELSE @fecha END,
    RevocadoEn = SYSUTCDATETIME()
OUTPUT 'Cuentas.CuentaAutorizado', CAST(inserted.IdCuentaAutorizado AS varchar(80)), 'finalizado' INTO @movido
FROM Cuentas.CuentaAutorizado AS a
JOIN Cuentas.Cuenta AS c ON c.IdCuenta = a.IdCuenta
WHERE a.RevocadoEn IS NULL AND (a.FechaFin IS NULL OR a.FechaFin >= @fecha)
  AND (c.IdCliente = @repetida AND a.IdClienteAutorizado = @principal
       OR c.IdCliente = @principal AND a.IdClienteAutorizado = @repetida
       OR a.IdClienteAutorizado = @repetida AND EXISTS (
            SELECT 1 FROM Cuentas.CuentaAutorizado AS p
            WHERE p.IdCuenta = a.IdCuenta AND p.IdClienteAutorizado = @principal AND p.Rol = a.Rol
              AND p.RevocadoEn IS NULL AND (p.FechaFin IS NULL OR p.FechaFin >= @fecha)));
UPDATE a SET IdClienteAutorizado = @principal
OUTPUT 'Cuentas.CuentaAutorizado', CAST(inserted.IdCuentaAutorizado AS varchar(80)), 'movido' INTO @movido
FROM Cuentas.CuentaAutorizado AS a
JOIN Cuentas.Cuenta AS c ON c.IdCuenta = a.IdCuenta
WHERE a.IdClienteAutorizado = @repetida AND c.IdCliente <> @principal
  AND (a.IdVersionRepresentacion IS NULL
       OR EXISTS (SELECT 1 FROM @versiones AS v WHERE v.IdVersion = a.IdVersionRepresentacion));
UPDATE a SET IdClienteRelacion = q.IdVigente
FROM Cuentas.CuentaAutorizado AS a
JOIN @queda AS q ON q.IdRelacion = a.IdClienteRelacion
WHERE q.IdVigente IS NOT NULL AND a.RevocadoEn IS NULL;
DELETE c FROM Clientes.ConsentimientoEmpresarial AS c
JOIN @versiones AS v ON v.IdVersion = c.IdVersion
WHERE c.IdFirmante = @repetida;
DELETE r FROM Clientes.RepresentanteEmpresarial AS r
JOIN @versiones AS v ON v.IdVersion = r.IdVersion
WHERE r.IdRepresentante = @repetida;

-- 4. Dos empresas: manda la representación de la principal. Si no tiene, pasa la otra.
IF NOT EXISTS (SELECT 1 FROM Clientes.RepresentacionEmpresarial WHERE IdCliente = @principal)
    UPDATE Clientes.RepresentacionEmpresarial SET IdCliente = @principal
    OUTPUT 'Clientes.RepresentacionEmpresarial', CAST(inserted.IdVersion AS varchar(80)), 'movido' INTO @movido
    WHERE IdCliente = @repetida;
ELSE
BEGIN
    DECLARE @vigente int = (
        SELECT TOP (1) IdVersion FROM Clientes.RepresentacionEmpresarial
        WHERE IdCliente = @principal AND FechaInicio <= @fecha AND (FechaFin IS NULL OR FechaFin >= @fecha)
        ORDER BY FechaInicio DESC);
    UPDATE a SET IdVersionRepresentacion = @vigente
    FROM Cuentas.CuentaAutorizado AS a
    JOIN Clientes.RepresentacionEmpresarial AS v ON v.IdVersion = a.IdVersionRepresentacion
    JOIN Clientes.RepresentanteEmpresarial AS p
      ON p.IdVersion = @vigente AND p.IdRepresentante = a.IdClienteAutorizado
    WHERE v.IdCliente = @repetida AND a.RevocadoEn IS NULL
      AND (a.FechaFin IS NULL OR a.FechaFin >= @fecha);
    UPDATE a SET FechaFin = CASE WHEN a.FechaInicio > @fecha THEN a.FechaInicio ELSE @fecha END,
        RevocadoEn = SYSUTCDATETIME()
    OUTPUT 'Cuentas.CuentaAutorizado', CAST(inserted.IdCuentaAutorizado AS varchar(80)), 'finalizado' INTO @movido
    FROM Cuentas.CuentaAutorizado AS a
    JOIN Clientes.RepresentacionEmpresarial AS v ON v.IdVersion = a.IdVersionRepresentacion
    WHERE v.IdCliente = @repetida AND a.RevocadoEn IS NULL
      AND (a.FechaFin IS NULL OR a.FechaFin >= @fecha);
    UPDATE Clientes.RepresentacionEmpresarial
    SET FechaFin = CASE WHEN FechaInicio > @fecha THEN FechaInicio ELSE @fecha END
    OUTPUT 'Clientes.RepresentacionEmpresarial', CAST(inserted.IdVersion AS varchar(80)), 'finalizado' INTO @movido
    WHERE IdCliente = @repetida AND (FechaFin IS NULL OR FechaFin > @fecha);
END;

-- 5. Documentos, archivos y direcciones. Los archivos van en una sola instrucción porque
--    cada versión se enlaza con la anterior del mismo cliente.
UPDATE Clientes.ClienteArchivo SET IdCliente = @principal
OUTPUT 'Clientes.ClienteArchivo', CAST(inserted.IdArchivo AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Clientes.ClienteDocumento SET IdCliente = @principal, Principal = 0
OUTPUT 'Clientes.ClienteDocumento', CAST(inserted.IdDocumento AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE d SET IdCliente = @principal,
    EsPrincipal = CASE WHEN EXISTS (
        SELECT 1 FROM Clientes.Direcciones AS p
        WHERE p.IdCliente = @principal AND p.EsPrincipal = 1 AND p.Estado = 'Activo')
        THEN 0 ELSE d.EsPrincipal END
OUTPUT 'Clientes.Direcciones', CAST(inserted.IdDireccion AS varchar(80)), 'movido' INTO @movido
FROM Clientes.Direcciones AS d
WHERE d.IdCliente = @repetida;

-- 6. Cuentas y créditos. Lo que la base mueve en cadena se anota antes de moverlo.
INSERT @movido (Tabla, Clave, Accion)
SELECT 'Tarjeta.Tarjeta', CAST(IdTarjeta AS varchar(80)), 'movido'
FROM Tarjeta.Tarjeta WHERE IdCliente = @repetida
UNION ALL
SELECT 'Credito.CreditoSolicitud', CAST(IdSolicitud AS varchar(80)), 'movido'
FROM Credito.CreditoSolicitud WHERE IdCliente = @repetida
UNION ALL
SELECT 'Credito.CreditoDesembolso', CAST(IdDesembolso AS varchar(80)), 'movido'
FROM Credito.CreditoDesembolso WHERE IdCliente = @repetida
UNION ALL
SELECT 'Sistema.AbsorcionNumero', CONCAT(CodigoOrigen COLLATE DATABASE_DEFAULT, '/', Tipo, '/',
    NumeroAnterior COLLATE DATABASE_DEFAULT), 'movido'
FROM Sistema.AbsorcionNumero WHERE IdCliente = @repetida;
UPDATE Cuentas.Cuenta SET IdCliente = @principal
OUTPUT 'Cuentas.Cuenta', CAST(inserted.IdCuenta AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE s SET IdCliente = @principal,
    EsVigente = CASE WHEN EXISTS (
        SELECT 1 FROM Credito.SituacionFinanciera AS p
        WHERE p.IdCliente = @principal AND p.EsVigente = 1) THEN 0 ELSE s.EsVigente END
OUTPUT 'Credito.SituacionFinanciera', CAST(inserted.IdSituacion AS varchar(80)), 'movido' INTO @movido
FROM Credito.SituacionFinanciera AS s
WHERE s.IdCliente = @repetida;
UPDATE Credito.Credito SET IdCliente = @principal
OUTPUT 'Credito.Credito', CAST(inserted.IdCredito AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Credito.Garante SET IdCliente = @principal
OUTPUT 'Credito.Garante', CAST(inserted.IdGarante AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;

-- 7. Lo demás que identifica a la persona.
UPDATE Tarjeta.EnviosTarjeta SET IdCliente = @principal
OUTPUT 'Tarjeta.EnviosTarjeta', CAST(inserted.IdEnvio AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Caja.AtencionSocio SET IdCliente = @principal
OUTPUT 'Caja.AtencionSocio', CAST(inserted.IdAtencion AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Clientes.SeguimientoTarea SET IdCliente = @principal
OUTPUT 'Clientes.SeguimientoTarea', CONCAT(inserted.Evento, '/', inserted.IdReferencia, '/',
    CONVERT(char(8), inserted.FechaHito, 112)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Transacciones.TransaccionPersona SET IdCliente = @principal
OUTPUT 'Transacciones.TransaccionPersona', CAST(inserted.IdTransaccion AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Transacciones.OperacionInusual SET IdCliente = @principal
OUTPUT 'Transacciones.OperacionInusual', CAST(inserted.IdOperacion AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
-- El de la cuenta ya cambió con ella; éste es el número de cliente en la entidad absorbida.
UPDATE Sistema.AbsorcionNumero SET IdCliente = @principal
WHERE IdCliente = @repetida AND IdCuenta IS NULL;
UPDATE Organizacion.MiembroGobierno SET IdCliente = @principal
OUTPUT 'Organizacion.MiembroGobierno', CAST(inserted.IdMiembro AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Organizacion.DignidadGobierno SET IdCliente = @principal
OUTPUT 'Organizacion.DignidadGobierno', CAST(inserted.IdDignidad AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;

-- Avisos: pasa la preferencia del canal que la principal no había definido. El historial de
-- envíos no se modifica, así que una baja u oposición posterior a lo último que consta en la
-- principal se registra también en ella. Una autorización no se copia.
UPDATE r SET IdCliente = @principal
OUTPUT 'Notificaciones.PreferenciaAviso', CAST(inserted.Canal AS varchar(80)), 'movido' INTO @movido
FROM Notificaciones.PreferenciaAviso AS r
WHERE r.IdCliente = @repetida
  AND NOT EXISTS (SELECT 1 FROM Notificaciones.PreferenciaAviso AS p
                  WHERE p.IdCliente = @principal AND p.Canal = r.Canal);
INSERT Notificaciones.Suscripcion (IdCliente, TipoEnvio, Accion, Medio, Referencia, RegistradoPor)
OUTPUT 'Notificaciones.Suscripcion', CAST(inserted.IdSuscripcion AS varchar(80)), 'copiado' INTO @movido
SELECT @principal, r.TipoEnvio, r.Accion, r.Medio, CONCAT(N'Unión de fichas, solicitud ', @solicitud), @actor
FROM Notificaciones.Suscripcion AS r
WHERE r.IdCliente = @repetida AND r.Accion IN ('BAJA', 'OPOSICION')
  AND NOT EXISTS (SELECT 1 FROM Notificaciones.Suscripcion AS s
                  WHERE s.IdCliente IN (@principal, @repetida) AND s.TipoEnvio = r.TipoEnvio
                    AND s.IdSuscripcion > r.IdSuscripcion);

-- 8. Límites propios: si las dos fichas tienen uno para la misma operación, queda el menor.
UPDATE r SET Estado = 'C'
OUTPUT 'Parametros.LimiteOperacion', CAST(inserted.IdLimiteOperacion AS varchar(80)), 'finalizado' INTO @movido
FROM Parametros.LimiteOperacion AS r
JOIN Parametros.LimiteOperacion AS p
  ON p.IdClienteLimite = @principal AND p.Estado = 'A'
 AND p.CodigoTipoTransaccion = r.CodigoTipoTransaccion
 AND COALESCE(p.IdCanal, 0) = COALESCE(r.IdCanal, 0)
WHERE r.IdClienteLimite = @repetida AND r.Estado = 'A'
  AND (r.VigenciaHasta < @fecha
       OR (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= @fecha)
          AND COALESCE(p.MontoMaximoDiario, 9999999999999999)
              <= COALESCE(r.MontoMaximoDiario, 9999999999999999));
UPDATE p SET Estado = 'C'
OUTPUT 'Parametros.LimiteOperacion', CAST(inserted.IdLimiteOperacion AS varchar(80)), 'finalizado' INTO @movido
FROM Parametros.LimiteOperacion AS p
WHERE p.IdClienteLimite = @principal AND p.Estado = 'A'
  AND EXISTS (SELECT 1 FROM Parametros.LimiteOperacion AS r
              WHERE r.IdClienteLimite = @repetida AND r.Estado = 'A'
                AND r.CodigoTipoTransaccion = p.CodigoTipoTransaccion
                AND COALESCE(r.IdCanal, 0) = COALESCE(p.IdCanal, 0));
UPDATE Parametros.LimiteOperacion SET IdClienteLimite = @principal
OUTPUT 'Parametros.LimiteOperacion', CAST(inserted.IdLimiteOperacion AS varchar(80)), 'movido' INTO @movido
WHERE IdClienteLimite = @repetida;

-- 9. Correos. El principal de la repetida pasa como adicional; los que ya están o no
--    caben en el máximo quedan inactivos. La ficha cerrada libera su correo al final.
DECLARE @correo varchar(150), @verificado int, @verificado_en datetime2(3), @cupo int;
SELECT @correo = NULLIF(LOWER(LTRIM(RTRIM(Email))), ''), @verificado = EmailVerificadoPor,
       @verificado_en = FechaEmailVerificado
FROM Clientes.Cliente WHERE IdCliente = @repetida;
DECLARE @tiene TABLE (Email varchar(150) NOT NULL);
INSERT @tiene (Email)
SELECT LOWER(LTRIM(RTRIM(Email))) FROM Clientes.Cliente WHERE IdCliente = @principal AND Email IS NOT NULL
UNION SELECT Email FROM Clientes.ClienteEmail WHERE IdCliente = @principal AND Estado = 'A';
SET @cupo = @tope - (SELECT COUNT(*) FROM Clientes.ClienteEmail WHERE IdCliente = @principal AND Estado = 'A');
IF @correo IS NOT NULL AND NOT EXISTS (SELECT 1 FROM @tiene WHERE Email = @correo)
BEGIN
    INSERT Clientes.ClienteEmail (IdCliente, Email, Etiqueta, Estado, VerificadoPor, FechaVerificacion, CreadoPor)
    OUTPUT 'Clientes.ClienteEmail', CAST(inserted.IdClienteEmail AS varchar(80)), 'copiado' INTO @movido
    VALUES (@principal, @correo, 'Ficha unida', CASE WHEN @cupo > 0 THEN 'A' ELSE 'I' END,
            CASE WHEN @verificado_en IS NOT NULL THEN @verificado END,
            CASE WHEN @verificado IS NOT NULL THEN @verificado_en END, @actor);
    INSERT @tiene (Email) VALUES (@correo);
    SET @cupo = @cupo - 1;
END;
WITH orden AS (
    SELECT e.Estado, ROW_NUMBER() OVER (
        ORDER BY CASE WHEN EXISTS (SELECT 1 FROM @tiene AS t WHERE t.Email = e.Email) THEN 1 ELSE 0 END,
                 CASE WHEN e.VerificadoPor IS NULL THEN 1 ELSE 0 END, e.IdClienteEmail) AS Puesto,
        CASE WHEN EXISTS (SELECT 1 FROM @tiene AS t WHERE t.Email = e.Email) THEN 1 ELSE 0 END AS Repetido
    FROM Clientes.ClienteEmail AS e
    WHERE e.IdCliente = @repetida AND e.Estado = 'A')
UPDATE orden SET Estado = 'I' WHERE Repetido = 1 OR Puesto > @cupo;
UPDATE Clientes.ClienteEmail SET IdCliente = @principal
OUTPUT 'Clientes.ClienteEmail', CAST(inserted.IdClienteEmail AS varchar(80)), 'movido' INTO @movido
WHERE IdCliente = @repetida;
UPDATE Clientes.Cliente
SET Email = CONCAT('eliminado.', @repetida, '@anonimizado.invalid'),
    EmailVerificadoPor = NULL, FechaEmailVerificado = NULL
WHERE IdCliente = @repetida AND @correo IS NOT NULL;

IF EXISTS (SELECT 1 FROM Cuentas.Cuenta WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Tarjeta.Tarjeta WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Credito.CreditoSolicitud WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Credito.CreditoDesembolso WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Credito.Credito WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Credito.Garante WHERE IdCliente = @repetida)
   OR EXISTS (SELECT 1 FROM Sistema.AbsorcionNumero WHERE IdCliente = @repetida)
    THROW 58460, N'Quedaron productos en la ficha repetida.', 1;
SELECT Tabla, Clave, Accion FROM @movido ORDER BY Tabla, Accion, Clave;
""")


def mover(
    conn: Connection,
    *,
    principal: int,
    repetida: int,
    fecha: date,
    actor: int,
    id_solicitud: int,
    maximo_correos: int,
) -> dict[str, Any]:
    """Devuelve qué filas cambiaron, por tabla y acción y sin datos personales."""
    filas = conn.execute(
        _MOVER,
        {
            "principal": principal,
            "repetida": repetida,
            "fecha": fecha,
            "actor": actor,
            "solicitud": id_solicitud,
            "tope": maximo_correos,
        },
    ).all()
    resumen: dict[str, dict[str, list[str]]] = {}
    for tabla, clave, accion in filas:
        resumen.setdefault(tabla, {}).setdefault(accion, []).append(clave)
    return resumen
