"""Acumulado de retiros que comparten ventanilla y los canales electrónicos."""

from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema

_CONSUMO = text("""
    SELECT COALESCE(SUM(CASE WHEN t.IdCuenta = :cuenta THEN t.Monto END), 0)
               AS acumulado_cuenta,
           COALESCE(SUM(CASE WHEN COALESCE(p.IdCliente, c.IdCliente) = :persona
                             THEN t.Monto END), 0) AS acumulado_persona
    FROM Transacciones.Transaccion AS t
    JOIN Cuentas.Cuenta AS c ON c.IdCuenta = t.IdCuenta AND c.IdEntidad = t.IdEntidad
    LEFT JOIN Transacciones.TransaccionPersona AS p
           ON p.IdTransaccion = t.IdTransaccion AND p.IdEntidad = t.IdEntidad
    WHERE t.IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))
      AND t.IdFechaContable = :fecha AND t.TipoTransaccion = 'Retiro'
      AND t.TipoOperacion = 'Normal' AND t.Estado = 'Completada'
      AND (t.IdCuenta = :cuenta OR COALESCE(p.IdCliente, c.IdCliente) = :persona)
""")


def acumulado(
    conn: Connection, cuenta: int, persona: int, fecha_contable: int
) -> tuple[Decimal, Decimal]:
    fila = conn.execute(
        _CONSUMO, {"cuenta": cuenta, "persona": persona, "fecha": fecha_contable}
    ).one()
    return Decimal(fila.acumulado_cuenta), Decimal(fila.acumulado_persona)


def supera_limite(
    conn: Connection, cuenta: int, persona: int, fecha_contable: int, monto: Decimal
) -> bool:
    limites = conn.execute(
        text("""
            SELECT MIN(CASE WHEN l.IdClienteLimite IS NULL THEN l.MontoMaximoDiario END)
                       AS limite_cuenta,
                   MIN(CASE WHEN l.IdClienteLimite = :persona THEN l.MontoMaximoDiario END)
                       AS limite_persona
            FROM Parametros.LimiteOperacion AS l WITH (HOLDLOCK)
            JOIN Contabilidad.FechaContable AS f
              ON f.IdFechaContable = :fecha AND f.IdEntidad = l.IdEntidad
            WHERE l.IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))
              AND l.CodigoTipoTransaccion = 'Retiro' AND l.IdCanal IS NULL AND l.Estado = 'A'
              AND (l.IdClienteLimite IS NULL OR l.IdClienteLimite = :persona)
              AND l.VigenciaDesde <= f.Fecha AND (l.VigenciaHasta IS NULL OR f.Fecha <= l.VigenciaHasta)
        """),
        {"fecha": fecha_contable, "persona": persona},
    ).one()
    if limites.limite_cuenta is None and limites.limite_persona is None:
        return False

    # El núcleo ya bloqueó la cuenta. Este bloqueo cubre a la misma persona incluso
    # cuando retira de dos cuentas distintas. Ambos se liberan al confirmar el retiro.
    if limites.limite_persona is not None:
        codigo = conn.execute(
            text("""
                SET NOCOUNT ON;
                DECLARE @entidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));
                DECLARE @recurso nvarchar(255) = CONCAT(
                    :recurso, CASE WHEN @entidad <> 1 THEN CONCAT(N':', @entidad) END
                );
                DECLARE @resultado int;
                EXEC @resultado = sys.sp_getapplock @Resource=@recurso, @LockMode='Exclusive',
                     @LockOwner='Transaction', @LockTimeout=5000;
                SELECT @resultado;
            """),
            {"recurso": f"Parametros.LimiteRetiro:{persona}:{fecha_contable}"},
        ).scalar_one()
        if codigo < 0:
            raise problema(
                409, "LIMITE_RETIRO_OCUPADO", "Intente nuevamente el retiro."
            )

    por_cuenta, por_persona = acumulado(conn, cuenta, persona, fecha_contable)
    return (
        limites.limite_cuenta is not None and por_cuenta + monto > limites.limite_cuenta
    ) or (
        limites.limite_persona is not None
        and por_persona + monto > limites.limite_persona
    )
