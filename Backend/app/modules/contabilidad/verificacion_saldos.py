"""E4-08 (#386) · Verificación nocturna de los saldos guardados y su corrección.

`CuentasContables.Saldo` es un acumulado: cada asiento contabilizado le suma su efecto a
la cuenta y a sus superiores (`usp_E401_AplicarSaldos`). Aquí se vuelve a calcular desde
las líneas, con la misma regla, y se compara:

- `ejecutar` (tarea `CON_VERIFICAR_SALDOS`): solo lee. Reporta cada cuenta distinta con un
  evento `CON_SALDO_DIFERENCIA`; nunca corrige.
- `corregir`: deja el saldo igual a sus líneas y audita el antes y el después de cada
  cuenta (`CON_SALDO_CORREGIDO`) en la misma transacción. La lanza una persona:

    python -m app.modules.contabilidad.verificacion_saldos --por <id WorkOS> --motivo "..."
    (solo muestra lo que cambiaría; con --aplicar lo guarda)
"""

import argparse
import logging
import sys
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.security import audit
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.security.operador import encolar_evento
from app.core.tareas.ejecutor import Conteo
from app.modules.contabilidad.repository import bloquear_contabilizacion

logger = logging.getLogger(__name__)

_TABLA = "Contabilidad.CuentasContables"

# Un asiento REVERSADO sigue contando: su efecto lo quita el asiento de reverso, que
# también está contabilizado. El neto sube sin signo y cada cuenta aplica su naturaleza.
_COMPARAR = text("""
    WITH lineas AS (
        SELECT m.IdCuentaContable,
               SUM(CASE WHEN m.TipoMovimiento = 'DEBITO'
                        THEN m.Monto ELSE -m.Monto END) AS Neto
        FROM Contabilidad.MovimientosContables AS m
        JOIN Contabilidad.AsientoContable AS a
          ON a.IdAsientoContable = m.IdAsientoContable
        WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
        GROUP BY m.IdCuentaContable
    ),
    arbol AS (
        SELECT c.IdCuentaContable, c.IdCuentaSuperior, l.Neto
        FROM lineas AS l
        JOIN Contabilidad.CuentasContables AS c
          ON c.IdCuentaContable = l.IdCuentaContable
        UNION ALL
        SELECT p.IdCuentaContable, p.IdCuentaSuperior, h.Neto
        FROM arbol AS h
        JOIN Contabilidad.CuentasContables AS p
          ON p.IdCuentaContable = h.IdCuentaSuperior
    ),
    sumas AS (
        SELECT IdCuentaContable, SUM(Neto) AS Neto
        FROM arbol GROUP BY IdCuentaContable
    )
    SELECT c.IdCuentaContable, c.CodigoCuenta, c.Estado, c.Saldo,
           CONVERT(decimal(18, 2), CASE c.Naturaleza
               WHEN 'DEUDORA' THEN COALESCE(s.Neto, 0)
               ELSE -COALESCE(s.Neto, 0) END) AS SaldoLineas
    FROM Contabilidad.CuentasContables AS c
    LEFT JOIN sumas AS s ON s.IdCuentaContable = c.IdCuentaContable
    ORDER BY c.IdCuentaContable
""")


@dataclass(frozen=True)
class Diferencia:
    id_cuenta: int
    codigo: str
    activa: bool
    guardado: Decimal
    lineas: Decimal

    @property
    def diferencia(self) -> Decimal:
        return self.guardado - self.lineas


class CorreccionRechazada(RuntimeError):
    """La corrección no se aplica; el mensaje dice por qué."""


def comparar(conn: Connection) -> tuple[int, list[Diferencia]]:
    """Cuentas revisadas y las que no coinciden. Toma el bloqueo de contabilización:
    sin él, un asiento a medio aplicar parecería una diferencia."""
    bloquear_contabilizacion(conn)
    filas = conn.execute(_COMPARAR).all()
    return len(filas), [
        Diferencia(int(id_), str(codigo), bool(activa), guardado, lineas)
        for id_, codigo, activa, guardado, lineas in filas
        if guardado != lineas
    ]


def ejecutar() -> Conteo:
    """CON_VERIFICAR_SALDOS. Con diferencias, la ejecución queda como `Parcial`."""
    with get_engine("cooperativa").begin() as conn:
        revisadas, diferencias = comparar(conn)
    if diferencias:
        logger.error("CON_SALDO_DIFERENCIA cuentas=%d", len(diferencias))
        # Todos los reportes o ninguno: si falla la bitácora, la tarea queda Fallida
        with get_engine("seguridad").begin() as conn:
            for d in diferencias:
                audit.registrar_en_transaccion(
                    conn,
                    audit.EventoAuditoria(
                        accion="CON_SALDO_DIFERENCIA",
                        tabla=_TABLA,
                        id_registro=str(d.id_cuenta),
                        resultado="Fallido",
                        usuario=None,
                        ip=None,
                        descripcion=(
                            f"La cuenta {d.codigo} guarda {d.guardado} y sus líneas "
                            f"suman {d.lineas}; diferencia {d.diferencia}."
                        ),
                        canal="SISTEMA",
                        cambios={
                            "codigoCuenta": d.codigo,
                            "saldoGuardado": str(d.guardado),
                            "saldoLineas": str(d.lineas),
                            "diferencia": str(d.diferencia),
                        },
                        sujeto=SUJETO_SISTEMA,
                    ),
                )
    return Conteo(procesados=revisadas, errores=len(diferencias))


def corregir(conn: Connection, sujeto: str, motivo: str) -> list[Diferencia]:
    """Deja cada saldo igual a sus líneas. Exige la transacción abierta del llamador."""
    _, diferencias = comparar(conn)
    # CK_CuentasContables_InactivaSinSaldo: una cuenta inactiva no puede tener saldo
    inactivas = [d.codigo for d in diferencias if not d.activa and d.lineas]
    if inactivas:
        raise CorreccionRechazada(
            "Hay cuentas inactivas con líneas que no suman cero: "
            + ", ".join(inactivas)
        )
    for d in diferencias:
        conn.execute(
            text(
                "UPDATE Contabilidad.CuentasContables "
                "SET Saldo = :saldo, FechaModificacion = SYSDATETIME() "
                "WHERE IdCuentaContable = :id"
            ),
            {"saldo": d.lineas, "id": d.id_cuenta},
        )
        encolar_evento(
            conn,
            codigo="CON_SALDO_CORREGIDO",
            sujeto=sujeto,
            organizacion=None,
            roles=[],
            agencia=None,
            sesion="",
            origen="",
            canal="SISTEMA",
            tabla=_TABLA,
            id_objetivo=str(d.id_cuenta),
            descripcion=f"Saldo de la cuenta {d.codigo} recalculado desde sus líneas.",
            cambios={
                "antes": {"saldo": str(d.guardado)},
                "despues": {"saldo": str(d.lineas)},
                "codigoCuenta": d.codigo,
                "motivo": motivo,
            },
        )
    return diferencias


def _usuario_activo(sujeto: str) -> bool:
    with get_engine("seguridad").connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT 1 FROM Organizacion.Usuarios "
                    "WHERE KeyUsuario = :sujeto AND Estado = 'Activo'"
                ),
                {"sujeto": sujeto},
            ).first()
            is not None
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m app.modules.contabilidad.verificacion_saldos",
        description="Recalcula los saldos contables desde sus líneas.",
    )
    ap.add_argument("--por", required=True, help="id de WorkOS de quien corrige")
    ap.add_argument("--motivo", required=True)
    ap.add_argument("--aplicar", action="store_true", help="sin esto, solo muestra")
    a = ap.parse_args(argv)
    motivo = a.motivo.strip()
    if not motivo:
        print("La corrección exige un motivo.", file=sys.stderr)
        return 1
    if not _usuario_activo(a.por):
        print("El usuario no existe o no está activo.", file=sys.stderr)
        return 1
    try:
        with get_engine("cooperativa").begin() as conn:
            if a.aplicar:
                diferencias = corregir(conn, a.por, motivo)
            else:
                _, diferencias = comparar(conn)
    except CorreccionRechazada as exc:
        print(str(exc), file=sys.stderr)
        return 1
    for d in diferencias:
        print(f"{d.codigo}: {d.guardado} -> {d.lineas}")
    print(
        f"Cuentas {'corregidas' if a.aplicar else 'por corregir'}: {len(diferencias)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
