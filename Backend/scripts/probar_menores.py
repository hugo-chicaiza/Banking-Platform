"""CLI-I01 (#928, #929) sobre SQL Server real: débito y mayoría de edad.

Como `scripts.probar_lotes`: solo contra bases `*_desechable`. Arma un menor con su
tutor sobre una cuenta existente y deshace todo al terminar. No imprime datos.

    python -m scripts.probar_menores
"""

import sys
import traceback
from datetime import timedelta

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.modules.clientes import tareas
from app.modules.cuentas.service import cuenta_operable
from app.modules.parametros.service import hoy
from scripts.probar_fuga_api import B, _en, preparar

_MENOR = "MENOR_REQUIERE_REPRESENTANTE"


def _probar(conn: Connection) -> list[str] | None:
    """Fallos encontrados; None si B no tiene con qué armar el caso."""
    cuenta = conn.execute(
        text(
            "SELECT TOP (1) c.IdCuenta, c.IdCliente, c.IdSubProducto "
            "FROM Cuentas.Cuenta AS c "
            "JOIN Clientes.Cliente AS t ON t.IdCliente = c.IdCliente "
            "WHERE c.Estado = 'Activa' AND t.Estado = 'Activo' "
            "AND t.TipoCliente = 'Natural' AND NOT EXISTS (SELECT 1 "
            "FROM Cuentas.CuentaAutorizado AS a WHERE a.IdCuenta = c.IdCuenta) "
            "AND NOT EXISTS (SELECT 1 FROM Clientes.ClienteRelacion AS r "
            "WHERE r.IdCliente = c.IdCliente AND r.TipoRelacion = 'Tutor')"
        )
    ).one_or_none()
    if cuenta is None:
        return None
    tutor = conn.execute(
        text(
            "SELECT TOP (1) IdCliente FROM Clientes.Cliente WHERE Estado = 'Activo' "
            "AND TipoCliente = 'Natural' AND IdCliente <> :cliente "
            "AND FechaNacimiento < :adulto"
        ),
        {"cliente": cuenta.IdCliente, "adulto": hoy() - timedelta(days=30 * 365)},
    ).scalar()
    if tutor is None:
        return None
    nacer = text(
        "UPDATE Clientes.Cliente SET FechaNacimiento = :fecha WHERE IdCliente = :id"
    )
    inicio = hoy() - timedelta(days=30)
    conn.execute(
        nacer, {"fecha": hoy() - timedelta(days=10 * 365), "id": cuenta.IdCliente}
    )
    relacion = conn.execute(
        text(
            "SET NOCOUNT ON; DECLARE @ids TABLE (Id int); "
            "INSERT Clientes.ClienteRelacion (IdCliente, IdClienteRelacionado, "
            "TipoRelacion, FechaInicio, FechaCreacion) OUTPUT inserted.IdRelacion "
            "INTO @ids VALUES (:cliente, :tutor, 'Tutor', :inicio, SYSUTCDATETIME()); "
            "SELECT Id FROM @ids;"
        ),
        {"cliente": cuenta.IdCliente, "tutor": tutor, "inicio": inicio},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT Cuentas.CuentaAutorizado (IdCuenta, IdClienteAutorizado, Rol, "
            "IdClienteRelacion, FechaInicio, CreadoPor, FechaCreacion) VALUES "
            "(:cuenta, :tutor, 'Tutor', :relacion, :inicio, 0, SYSUTCDATETIME())"
        ),
        {
            "cuenta": cuenta.IdCuenta,
            "tutor": tutor,
            "relacion": relacion,
            "inicio": inicio,
        },
    )
    fallos: list[str] = []
    por_cajero = cuenta_operable(conn, cuenta.IdCuenta, "D", "ATM")[1]
    en_ventanilla = cuenta_operable(conn, cuenta.IdCuenta, "D", "VENT")[1]
    if _MENOR not in por_cajero:
        fallos.append("el cajero automático admite debitar la cuenta de un menor")
    if _MENOR in en_ventanilla or "MENOR_SIN_TUTOR" in en_ventanilla:
        fallos.append("la ventanilla rechaza a un menor con tutor autorizado")

    conn.execute(
        nacer, {"fecha": hoy() - timedelta(days=19 * 365), "id": cuenta.IdCliente}
    )
    mayoria = hoy() - timedelta(days=1)
    if not tareas._revocar_tutor(conn, cuenta.IdCliente, mayoria):
        fallos.append("a la mayoría de edad no se revocó nada")
    abiertos = conn.execute(
        text(
            "SELECT (SELECT COUNT(*) FROM Cuentas.CuentaAutorizado "
            "WHERE IdCuenta = :cuenta AND RevocadoEn IS NULL) "
            "+ (SELECT COUNT(*) FROM Clientes.ClienteRelacion "
            "WHERE IdRelacion = :relacion AND FinalizadoEn IS NULL)"
        ),
        {"cuenta": cuenta.IdCuenta, "relacion": relacion},
    ).scalar_one()
    if abiertos:
        fallos.append("quedó abierta la tutela o la autorización")
    if tareas._revocar_tutor(conn, cuenta.IdCliente, mayoria):
        fallos.append("repetir la revocación vuelve a escribir")
    subproducto = conn.execute(
        text("SELECT IdSubProducto FROM Cuentas.Cuenta WHERE IdCuenta = :id"),
        {"id": cuenta.IdCuenta},
    ).scalar_one()
    if subproducto != cuenta.IdSubProducto:
        fallos.append("la cuenta cambió de subproducto")
    return fallos


def main() -> int:
    try:
        preparar()
        with _en(B), get_engine("cooperativa").connect() as conn:
            try:
                fallos = _probar(conn)
            finally:
                conn.rollback()
    except Exception as exc:  # noqa: BLE001 - log público: tipo y sitio, sin datos
        sitio = traceback.extract_tb(exc.__traceback__)[-1]
        print(f"fallo: {type(exc).__name__} en {sitio.name}:{sitio.lineno}")
        return 1
    if fallos is None:
        print("aviso: #928 sin cuenta o tutor adulto en B para armar el caso")
        return 0
    for fallo in fallos:
        print(f"fallo: {fallo}")
    if not fallos:
        print(
            "criterio #928/#929: el menor no se debita por cajero automático y sí en "
            "ventanilla con tutor; a la mayoría se revoca y el subproducto se conserva"
        )
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
