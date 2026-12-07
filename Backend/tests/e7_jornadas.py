"""Jornadas de laboratorio E7 independientes de corridas anteriores.

Las pruebas SQL de ventanilla compartían jornadas persistentes (p. ej. la del cajero 8):
su efectivo variaba de corrida en corrida según qué retiro concurrente ganaba, y la prueba
dependía de ese saldo acumulado. Cada corrida abre aquí una jornada nueva con efectivo
conocido y con `DineroInicial` igual a la dotación INICIAL, que es lo que usa
`calcular_totales` como efectivo de partida.
"""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Connection, text


def jornada_nueva(conn: Connection, id_usuario: int, dotacion: Decimal) -> int:
    """Cierra la jornada abierta del cajero ficticio y abre otra con `dotacion` de efectivo."""
    return int(
        conn.scalar(
            text("""
            SET NOCOUNT ON;
            UPDATE Caja.JornadasCaja
            SET Estado = 'CERRADA',
                FechaHoraCierre = CASE WHEN FechaHoraApertura >= SYSDATETIME()
                    THEN DATEADD(second,1,FechaHoraApertura) ELSE SYSDATETIME() END
            WHERE IdUsuario = :u AND Estado = 'ABIERTA';
            INSERT Caja.CajaFisica (IdAgencia, CodigoCaja, Estado, FechaCreacion)
            VALUES ('001', :codigo, 1, SYSDATETIME());
            INSERT Caja.JornadasCaja (
                IdUsuario, IdCajaFisica, IdAgencia, FechaHoraApertura, DineroInicial, Estado
            ) VALUES (:u, CONVERT(int, SCOPE_IDENTITY()), '001', SYSDATETIME(), :monto, 'ABIERTA');
            DECLARE @jornada int = CONVERT(int, SCOPE_IDENTITY());
            DECLARE @boveda int = (SELECT IdBoveda FROM Boveda.Boveda WHERE CodigoBoveda = 'E7LAB');
            DECLARE @fecha int = (
                SELECT TOP (1) IdFechaContable FROM Contabilidad.FechaContable ORDER BY Fecha
            );
            INSERT Boveda.MovimientoBoveda (
                IdBoveda, TipoMovimiento, Naturaleza, Monto, SaldoAnterior, SaldoPosterior,
                AutorizadoPor, IdUsuarioMovimiento, IdFechaContable
            ) VALUES (@boveda, 'DotacionCaja', 'E', :monto, 100000, 100000 - :monto, 9, :u, @fecha);
            INSERT Caja.DotacionesCaja (
                IdJornadaCaja, IdBoveda, AutorizadoPor, Monto, TipoDotacion,
                IdMovimientoBoveda, IdFechaContable
            ) VALUES (@jornada, @boveda, 9, :monto, 'INICIAL', SCOPE_IDENTITY(), @fecha);
            SELECT @jornada;
            """),
            {"u": id_usuario, "monto": dotacion, "codigo": f"E7J-{uuid4().hex[:9]}"},
        )
    )


def dinero_inicial_consistente(conn: Connection, id_jornada: int) -> bool:
    """`DineroInicial` igual a la suma de la dotación INICIAL no anulada."""
    return bool(
        conn.scalar(
            text("""
            SELECT CASE WHEN j.DineroInicial = COALESCE((
                SELECT SUM(d.Monto) FROM Caja.DotacionesCaja d
                WHERE d.IdJornadaCaja = j.IdJornadaCaja AND d.TipoDotacion = 'INICIAL'
                  AND d.Estado <> 'ANULADA'), 0) THEN 1 ELSE 0 END
            FROM Caja.JornadasCaja j WHERE j.IdJornadaCaja = :id
            """),
            {"id": id_jornada},
        )
    )
