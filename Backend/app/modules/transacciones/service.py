"""Consulta y reverso supervisado de transacciones."""

from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import (
    agencia_de_consulta,
    exigir_agencia,
    exigir_agencia_autorizada,
)
from app.modules.caja import repository as caja_repo
from app.modules.caja.service import (
    decimal,
    orden_desde_texto,
    rango_fechas,
    saldo_esperado,
)
from app.modules.transacciones import repository as repo
from app.modules.transacciones.repository import Fila
from app.modules.transacciones.schemas import (
    PageTransaccion,
    RechazoSinCuenta,
    Transaccion,
)

# Roles que ven transacciones de todas las agencias. SUPERVISOR: solo la suya.
ROLES_GLOBALES = frozenset({"AUDITOR", "CONTADOR", "ADMIN"})


def _transaccion(fila: Fila) -> Transaccion:
    return Transaccion(
        id_transaccion=fila["IdTransaccion"],
        numero_comprobante=fila["NumeroComprobante"],
        registro_unico=fila["RegistroUnico"],
        mti=fila["MTI"],
        stan=fila["STAN"],
        rrn=fila["RRN"],
        tipo_operacion=fila["TipoOperacion"],
        tipo_transaccion=fila["TipoTransaccion"],
        id_cuenta=fila["IdCuenta"],
        id_cuenta_destino=fila["IdCuentaDestino"],
        id_tarjeta=fila["IdTarjeta"],
        id_canal=fila["IdCanal"],
        id_terminal=fila["IdTerminal"],
        id_agencia=fila["IdAgencia"],
        id_jornada_caja=fila["IdJornadaCaja"],
        id_transaccion_relacionada=fila["IdTransaccionRelacionada"],
        monto=fila["Monto"],
        codigo_respuesta=fila["CodigoRespuesta"],
        estado=fila["Estado"],
        id_fecha_contable=fila["IdFechaContable"],
        fecha_hora_sistema=fila["FechaHoraSistema"],
        creado_por=fila["CreadoPor"],
    )


# --- TRX-01 --------------------------------------------------------------------------


def _rechazo_sin_cuenta(fila: Fila) -> RechazoSinCuenta:
    return RechazoSinCuenta(
        id_rechazo_sin_cuenta=fila["IdRechazoSinCuenta"],
        cuenta_solicitada=fila["IdCuenta"],
        tipo_transaccion=fila["TipoTransaccion"],
        id_canal=fila["IdCanal"],
        id_agencia=fila["IdAgencia"],
        id_jornada_caja=fila["IdJornadaCaja"],
        monto=fila["Monto"],
        codigo_respuesta=fila["CodigoRespuesta"],
        estado=fila["Estado"],
        fecha_hora_sistema=fila["FechaHoraSistema"],
        creado_por=fila["CreadoPor"],
    )


def listar_transacciones(
    conn: Connection,
    usuario: Usuario,
    id_cuenta: int | None,
    tipo_transaccion: str | None,
    estado: str | None,
    id_canal: int | None,
    id_agencia: str | None,
    desde: date,
    hasta: date,
    page: int,
    page_size: int,
    sort: str | None,
) -> PageTransaccion:
    alcance = agencia_de_consulta(usuario, id_agencia)
    if not (set(usuario.roles) & ROLES_GLOBALES) and alcance != exigir_agencia(usuario):
        raise problema(403, "SIN_ACCESO_AGENCIA", "No tiene acceso a esa agencia.")
    inicio, fin = rango_fechas(desde, hasta)
    orden = orden_desde_texto(sort, repo.ORDEN, ("fechaHoraSistema", "desc"))
    filas, total = repo.listar_transacciones(
        conn,
        {
            "id_cuenta": id_cuenta,
            "tipo_transaccion": tipo_transaccion,
            "estado": estado,
            "id_canal": id_canal,
            "id_agencia": id_agencia,
            "desde": inicio,
            "hasta": fin,
            "alcance": alcance,
        },
        orden,
        (page - 1) * page_size,
        page_size,
    )
    return PageTransaccion(
        items=[
            _rechazo_sin_cuenta(f)
            if f.get("IdRechazoSinCuenta") is not None
            else _transaccion(f)
            for f in filas
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# --- TRX-02: detalle de transacción ----------


def transaccion_no_encontrada() -> Exception:
    return problema(
        404,
        "TRANSACCION_NO_ENCONTRADA",
        "La transacción no existe.",
    )


def verificar_alcance(usuario: Usuario, fila: Fila) -> None:
    """Oculta las transacciones fuera de la agencia del supervisor."""
    try:
        exigir_agencia_autorizada(usuario, str(fila["AgenciaOperacion"]).strip())
    except HTTPException as exc:
        if exc.status_code == 403:
            raise transaccion_no_encontrada() from None
        raise
    if set(usuario.roles) & ROLES_GLOBALES:
        return

    if fila["AgenciaOperacion"] != exigir_agencia(usuario):
        raise transaccion_no_encontrada()


def obtener_transaccion(
    conn: Connection,
    usuario: Usuario,
    id_transaccion: int,
) -> Transaccion:
    fila = repo.obtener_transaccion(conn, id_transaccion)

    if fila is None:
        raise transaccion_no_encontrada()

    verificar_alcance(usuario, fila)

    return _transaccion(fila)


# --- TRX-03: reverso de transacciones ----------


_OPUESTO = {"C": "D", "D": "C"}


def verificar_cuentas_del_reverso(
    conn: Connection,
    movimientos: list[Fila],
    *,
    abonos_previos: dict[int, Decimal] | None = None,
) -> None:
    """Bloquea cada cuenta afectada y comprueba que admita el movimiento contrario.

    Un crédito original se reversa con un débito: el disponible (Saldo -
    SaldoRetenido) debe cubrirlo, o el reverso dejaría la cuenta en negativo.
    """
    debitos: dict[int, Decimal] = {}
    for movimiento in movimientos:
        id_cuenta = int(movimiento["IdCuenta"])
        debito = (
            decimal(movimiento["Monto"])
            if _OPUESTO[str(movimiento["TipoMovimiento"]).strip()] == "D"
            else Decimal(0)
        )
        debitos[id_cuenta] = debitos.get(id_cuenta, Decimal(0)) + debito

    # Orden fijo de bloqueo para que dos reversos no se crucen
    for id_cuenta in sorted(debitos):
        cuenta = repo.obtener_cuenta(conn, id_cuenta)

        if cuenta is None or cuenta["Estado"] != "Activa":
            raise problema(
                409,
                "CUENTA_NO_ACTIVA",
                "La cuenta no está Activa.",
            )

        abonos = (abonos_previos or {}).get(id_cuenta, Decimal(0))
        disponible = (
            decimal(cuenta["Saldo"]) - decimal(cuenta["SaldoRetenido"]) + abonos
        )

        if debitos[id_cuenta] > disponible:
            raise problema(
                422,
                "FONDOS_INSUFICIENTES",
                "El disponible de la cuenta no cubre el reverso.",
            )


def verificar_efectivo_del_reverso(
    conn: Connection, id_jornada: int, caja: Fila
) -> None:
    """Reversar un depósito saca efectivo de la caja."""

    if caja["Naturaleza"] != "I":
        return

    totales = caja_repo.calcular_totales(conn, id_jornada)

    if totales is None or saldo_esperado(totales) < decimal(caja["Monto"]):
        raise problema(
            409,
            "EFECTIVO_INSUFICIENTE_EN_CAJA",
            "La caja no tiene efectivo para el reverso.",
        )
