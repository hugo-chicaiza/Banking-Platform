"""Traspaso de una oficina a otra: cuentas, créditos y su asiento contable.

Se ejecuta al aprobar la reasignación, en la misma transacción. Se mueve el saldo de las
cuentas (capital, retenido contabilizado e interés devengado por pagar) y la posición de
los créditos de la oficina (cartera, interés por cobrar, provisión y suspenso). Los
resultados del ejercicio se quedan en la oficina que los generó.

Cada oficina recibe un asiento de la plantilla `ORG_TRASPASO_OFICINA`, que cuadra contra
su cuenta puente; el puente neto de las dos es cero. No hay cuentas fijas en el código.

El mayor se lleva por la oficina donde se opera: un depósito hecho en una oficina distinta
de la cuenta ya deja diferencias entre oficinas. El traspaso las conserva tal cual y la
oficina de origen puede quedar con ese saldo: se informa a quien aprueba y no bloquea.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Connection,
    Date,
    and_,
    case,
    column,
    func,
    insert,
    or_,
    select,
    table,
    update,
)

from app.core.api.errors import problema
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.service import (
    ahora_ecuador,
    fijar_fecha_contable,
    resolver_id_fecha_contable,
)
from app.modules.cuentas import intereses_repository, retenciones

PLANTILLA = "ORG_TRASPASO_OFICINA"
TIPO_EVENTO_CUENTA = "ReasignacionOficina"
_ROLES_DEPOSITO = ("CAPITAL", "RESTRINGIDO", "INTERES_POR_PAGAR")
_ROLES_CREDITO = (
    "CARTERA",
    "INTERES_POR_COBRAR",
    "PROVISION",
    "INTERES_SUSPENSO",
    "CONTRA_INTERES_SUSPENSO",
)
_CERO = Decimal(0)
_SIN_CORTE = "corte de cartera del mes anterior pendiente"

_CUENTA = table(
    "Cuenta",
    column("IdCuenta"),
    column("IdSubProducto"),
    column("IdAgencia"),
    column("Estado"),
    column("Saldo"),
    schema="Cuentas",
)
_EVENTO_CUENTA = table(
    "CuentaEvento",
    column("IdCuenta"),
    column("TipoEvento"),
    column("EstadoAnterior"),
    column("EstadoActual"),
    column("Detalle"),
    column("RealizadoPor"),
    column("IdAgencia"),
    column("FechaEvento"),
    schema="Cuentas",
)
_RETENCION = table(
    "Retencion",
    column("IdRetencion"),
    column("IdCuenta"),
    column("Monto"),
    column("MontoPagado"),
    column("Estado"),
    column("IdAsiento"),
    schema="Cuentas",
)
_CREDITO = table(
    "Credito",
    column("IdCredito"),
    column("IdSolicitud"),
    column("IdAgencia"),
    column("IdCuentaDesembolso"),
    column("CapitalPendiente"),
    column("Estado"),
    column("FechaDesembolso"),
    schema="Credito",
)
_EVENTO_CREDITO = table(
    "CreditoEvento",
    column("IdCredito"),
    column("TipoEvento"),
    column("Detalle"),
    column("UsuarioID"),
    schema="Credito",
)
_FECHA = table(
    "FechaContable",
    column("IdFechaContable"),
    column("Fecha", Date),
    schema="Contabilidad",
)
_TARJETA = table(
    "Tarjeta",
    column("IdCuenta"),
    column("IdAgencia"),
    schema="Tarjeta",
)
_SOLICITUD = table(
    "CreditoSolicitud",
    column("IdSolicitud"),
    column("IdAgencia"),
    schema="Credito",
)
_CORTE = table("CreditoCorteMensual", column("Anio"), column("Mes"), schema="Credito")
_CLASIFICACION = table(
    "CreditoClasificacion",
    column("IdCredito"),
    column("Anio"),
    column("Mes"),
    column("ProvisionEjercicio"),
    column("ProvisionAnteriores"),
    schema="Credito",
)
_ASIENTO = table(
    "AsientoContable",
    column("IdAsientoContable"),
    column("IdAgencia"),
    column("Estado"),
    column("IdTransaccion"),
    column("FechaSistema"),
    schema="Contabilidad",
)
_MOVIMIENTO = table(
    "MovimientosContables",
    column("IdAsientoContable"),
    column("IdCuentaContable"),
    column("IdAgencia"),
    column("TipoMovimiento"),
    column("Monto"),
    schema="Contabilidad",
)
_MAPEO = table(
    "CuentaProducto",
    column("IdClase"),
    column("IdCuentaContable"),
    schema="Contabilidad",
)
_CLASE = table(
    "ClaseCuentaProducto",
    column("IdClase"),
    column("CodigoRol"),
    schema="Contabilidad",
)
_CATALOGO = table(
    "CuentasContables",
    column("IdCuentaContable"),
    column("CodigoCuenta"),
    schema="Contabilidad",
)

_TRANSACCION = table(
    "Transaccion",
    column("IdTransaccion"),
    column("IdCuenta"),
    column("IdCuentaDestino"),
    schema="Transacciones",
)


def _bloquear(consulta: Any, tabla: Any) -> Any:
    return consulta.with_hint(tabla, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")


def _cuentas_de(origen: str) -> tuple[Any, ...]:
    """Cuentas que se trasladan. Se filtra por oficina y no por lista de ids: SQL Server
    admite 2100 parámetros y una oficina tiene miles de cuentas."""
    return (_CUENTA.c.IdAgencia == origen, _CUENTA.c.Estado != "Cerrada")


def _con_provision() -> Any:
    """Créditos cuya última calificación mantiene provisión, aunque ya estén cancelados:
    el corte mensual la concilia contra el mayor por la oficina actual del crédito."""
    ultima = _CLASIFICACION.alias("ultima")
    posterior = _CLASIFICACION.alias("posterior")
    hay_posterior = select(posterior.c.IdCredito).where(
        posterior.c.IdCredito == ultima.c.IdCredito,
        posterior.c.Anio * 12 + posterior.c.Mes > ultima.c.Anio * 12 + ultima.c.Mes,
    )
    return select(ultima.c.IdCredito).where(
        ultima.c.ProvisionEjercicio + ultima.c.ProvisionAnteriores != 0,
        ~hay_posterior.exists(),
    )


def _creditos_de(origen: str) -> tuple[Any, ...]:
    return (
        _CREDITO.c.IdAgencia == origen,
        or_(
            _CREDITO.c.Estado.in_(("Vigente", "Vencido")),
            _CREDITO.c.IdCredito.in_(_con_provision()),
        ),
    )


def cuentas(
    conn: Connection, origen: str, *, bloquear: bool = False
) -> list[dict[str, Any]]:
    consulta = (
        select(_CUENTA.c.IdCuenta, _CUENTA.c.IdSubProducto, _CUENTA.c.Estado)
        .add_columns(_CUENTA.c.Saldo)
        .where(*_cuentas_de(origen))
        .order_by(_CUENTA.c.IdCuenta)
    )
    if bloquear:
        consulta = _bloquear(consulta, _CUENTA)
    return [dict(f) for f in conn.execute(consulta).mappings()]


def creditos(
    conn: Connection, origen: str, *, bloquear: bool = False
) -> list[dict[str, Any]]:
    consulta = (
        select(_CREDITO.c.IdCredito, _CREDITO.c.IdCuentaDesembolso)
        .add_columns(_CREDITO.c.CapitalPendiente, _CREDITO.c.FechaDesembolso)
        .where(*_creditos_de(origen))
        .order_by(_CREDITO.c.IdCredito)
    )
    if bloquear:
        consulta = _bloquear(consulta, _CREDITO)
    return [dict(f) for f in conn.execute(consulta).mappings()]


def _cruzados(conn: Connection, origen: str) -> int:
    """Créditos vigentes cuya cuenta de débito está en otra oficina que la suya."""
    consulta = (
        select(func.count())
        .select_from(
            _CREDITO.join(_CUENTA, _CUENTA.c.IdCuenta == _CREDITO.c.IdCuentaDesembolso)
        )
        .where(
            _CREDITO.c.Estado.in_(("Vigente", "Vencido")),
            or_(
                and_(_CREDITO.c.IdAgencia == origen, _CUENTA.c.IdAgencia != origen),
                and_(_CREDITO.c.IdAgencia != origen, _CUENTA.c.IdAgencia == origen),
            ),
        )
    )
    return int(conn.execute(consulta).scalar_one())


def _fecha_contable(conn: Connection) -> date:
    """Día al que se contabiliza el traspaso: puede ir por delante del calendario."""
    id_fecha = resolver_id_fecha_contable(conn, ahora_ecuador())
    consulta = select(_FECHA.c.Fecha).where(_FECHA.c.IdFechaContable == id_fecha)
    return conn.execute(consulta).scalar_one()


def _corte_pendiente(conn: Connection, origen: str) -> bool:
    """El corte del mes anterior al del asiento compara el mayor de entonces con la
    oficina actual del crédito, también el de los que se cancelaron después: hay que
    correrlo antes de mover nada."""
    corte = _fecha_contable(conn).replace(day=1) - timedelta(days=1)
    desembolsados = select(func.count()).where(
        _CREDITO.c.IdAgencia == origen, _CREDITO.c.FechaDesembolso <= corte
    )
    if not conn.execute(desembolsados).scalar_one():
        return False
    hecho = select(func.count()).where(
        _CORTE.c.Anio == corte.year, _CORTE.c.Mes == corte.month
    )
    return not conn.execute(hecho).scalar_one()


def bloqueos(conn: Connection, origen: str) -> list[str]:
    """Lo que impide mover los créditos de la oficina."""
    pendientes = []
    if _cruzados(conn, origen):
        pendientes.append("créditos con la cuenta de débito en otra oficina")
    if _corte_pendiente(conn, origen):
        pendientes.append(_SIN_CORTE)
    return pendientes


def _cuentas_de_rol(conn: Connection, roles: tuple[str, ...]) -> list[int]:
    consulta = (
        select(_MAPEO.c.IdCuentaContable)
        .select_from(_MAPEO.join(_CLASE, _CLASE.c.IdClase == _MAPEO.c.IdClase))
        .where(_CLASE.c.CodigoRol.in_(roles))
        .distinct()
    )
    return [int(c) for c in conn.execute(consulta).scalars()]


def _mayor(conn: Connection, agencia: str, ids: list[int]) -> dict[int, Decimal]:
    """Neto deudor por cuenta contable de una oficina."""
    if not ids:
        return {}
    neto = func.sum(
        case(
            (_MOVIMIENTO.c.TipoMovimiento == "DEBITO", _MOVIMIENTO.c.Monto),
            else_=-_MOVIMIENTO.c.Monto,
        )
    )
    consulta = (
        select(_MOVIMIENTO.c.IdCuentaContable, neto)
        .select_from(
            _MOVIMIENTO.join(
                _ASIENTO,
                _ASIENTO.c.IdAsientoContable == _MOVIMIENTO.c.IdAsientoContable,
            )
        )
        .where(
            _MOVIMIENTO.c.IdAgencia == agencia,
            _MOVIMIENTO.c.IdCuentaContable.in_(ids),
            _ASIENTO.c.Estado.in_(("CONTABILIZADO", "REVERSADO")),
        )
        .group_by(_MOVIMIENTO.c.IdCuentaContable)
    )
    return {int(c): Decimal(str(v)) for c, v in conn.execute(consulta) if v}


def _posicion_depositos(
    conn: Connection, origen: str, filas: list[dict[str, Any]], fecha: date
) -> dict[int, Decimal]:
    """Neto deudor (negativo: son pasivos) que las cuentas aportan a cada contable."""
    posicion: dict[int, Decimal] = defaultdict(Decimal)
    saldos: dict[int, Decimal] = defaultdict(Decimal)
    subproducto = {f["IdCuenta"]: f["IdSubProducto"] for f in filas}
    for fila in filas:
        saldos[fila["IdSubProducto"]] += Decimal(str(fila["Saldo"]))
    if not filas:
        return posicion

    # El retenido con asiento está en su cuenta restringida, no en capital
    retenidas = conn.execute(
        select(_RETENCION.c.IdCuenta, _RETENCION.c.IdAsiento, _RETENCION.c.Monto)
        .add_columns(_RETENCION.c.MontoPagado)
        .select_from(
            _RETENCION.join(_CUENTA, _CUENTA.c.IdCuenta == _RETENCION.c.IdCuenta)
        )
        .where(
            *_cuentas_de(origen),
            _RETENCION.c.Estado == "Activa",
            _RETENCION.c.IdAsiento.is_not(None),
        )
    ).all()
    for cuenta, asiento, monto, pagado in retenidas:
        restante = Decimal(str(monto)) - Decimal(str(pagado or 0))
        _, restringida = retenciones._roles_originales(conn, asiento, monto)
        posicion[restringida] -= restante
        saldos[subproducto[cuenta]] -= restante

    for id_subproducto, saldo in sorted(saldos.items()):
        if saldo:
            capital = cuenta_contable(conn, id_subproducto, "CAPITAL", fecha)
            posicion[capital] -= saldo

    if intereses_repository.instalado(conn):
        for fila in intereses_repository.pendientes(conn, fecha):
            if fila.IdCuenta in subproducto and fila.Contabilizado:
                posicion[fila.IdPasivo] -= Decimal(str(fila.Contabilizado))
    return posicion


def _posicion_creditos(
    conn: Connection, origen: str, vigentes: list[dict[str, Any]]
) -> dict[int, Decimal]:
    """Los créditos solo se operan en su oficina y se mueven todos: su posición es el
    mayor de la oficina en las cuentas de sus roles. El capital debe coincidir."""
    ids = _cuentas_de_rol(conn, _ROLES_CREDITO)
    mayor = _mayor(conn, origen, ids)
    cartera = set(_cuentas_de_rol(conn, ("CARTERA",)))
    contable = sum((v for c, v in mayor.items() if c in cartera), _CERO)
    operativo = sum((Decimal(str(f["CapitalPendiente"])) for f in vigentes), _CERO)
    if contable != operativo:
        raise problema(
            409,
            "CARTERA_NO_CONCILIADA",
            f"La cartera contable de la oficina ({contable}) difiere del capital de "
            f"sus créditos ({operativo}). Concíliela antes de reasignar.",
        )
    return mayor


def _codigos(conn: Connection, ids: list[int]) -> dict[int, str]:
    consulta = select(_CATALOGO.c.IdCuentaContable, _CATALOGO.c.CodigoCuenta).where(
        _CATALOGO.c.IdCuentaContable.in_(ids)
    )
    return {int(c): str(codigo) for c, codigo in conn.execute(consulta)}


def diferencias(conn: Connection, origen: str) -> list[dict[str, Any]]:
    """Mayor de la oficina menos lo que suman sus cuentas y créditos, por contable.

    Tras reasignar es el saldo que queda en la oficina. Se informa al aprobador y no
    bloquea: las cuentas de uso automático no admiten asiento manual.
    """
    deposito = _cuentas_de_rol(conn, _ROLES_DEPOSITO)
    credito = _cuentas_de_rol(conn, _ROLES_CREDITO)
    mayor = _mayor(conn, origen, sorted({*deposito, *credito}))
    hoy = ahora_ecuador().date()
    operativo = dict(_posicion_depositos(conn, origen, cuentas(conn, origen), hoy))
    if creditos(conn, origen):
        operativo.update({c: v for c, v in mayor.items() if c in set(credito)})
    resto = {
        c: mayor.get(c, _CERO) - operativo.get(c, _CERO) for c in {*mayor, *operativo}
    }
    resto = {c: v for c, v in resto.items() if v}
    if not resto:
        return []
    codigos = _codigos(conn, list(resto))
    return [
        {"codigo_cuenta": codigos.get(c, str(c)), "importe": v}
        for c, v in sorted(resto.items())
    ]


def exigir_plantilla(conn: Connection) -> None:
    """Se comprueba al solicitar, para no aprobar un traspaso que no podrá contabilizar."""
    hoy = ahora_ecuador().date()
    plantilla = contabilidad.obtener_plantilla(conn, PLANTILLA, hoy)
    if plantilla is None or not plantilla["Estado"]:
        raise problema(
            409,
            "PLANTILLA_NO_DEFINIDA",
            f"Contabilidad debe aprobar la plantilla {PLANTILLA} antes de reasignar.",
        )


def _asentar(
    conn: Connection,
    posicion: dict[int, Decimal],
    agencia: str,
    clave: str,
    actor: int,
    ahora: datetime,
    id_fecha: int,
) -> int | None:
    """`posicion` es el neto deudor que entra en la oficina; negativo sale."""
    debitar = {c: v for c, v in posicion.items() if v > 0}
    acreditar = {c: -v for c, v in posicion.items() if v < 0}
    if not debitar and not acreditar:
        return None
    distribuciones: dict[tuple[str, str | None, str], dict[int, Decimal]] = {}
    if debitar:
        distribuciones["PRODUCTO", "CAPITAL", "PRINCIPAL"] = debitar
    if acreditar:
        distribuciones["CONTRAPRODUCTO", "CAPITAL", "TOTAL"] = acreditar
    try:
        return generar_asiento(
            conn,
            OperacionContable(
                PLANTILLA,
                clave,
                agencia,
                id_fecha,
                actor,
                ahora,
                {
                    "PRINCIPAL": sum(debitar.values(), _CERO),
                    "TOTAL": sum(acreditar.values(), _CERO),
                },
                distribuciones=distribuciones,
            ),
        )
    except ErrorContable as error:
        raise problema(409, "CONTABILIZACION_TRASPASO_RECHAZADA", str(error)) from error


def posicion(
    conn: Connection,
    origen: str,
    filas: list[dict[str, Any]],
    vigentes: list[dict[str, Any]],
) -> dict[int, Decimal]:
    """Neto deudor que se traslada. Falla si la cartera no concilia o falta una cuenta
    contable: se calcula también al solicitar, para no aprobar lo que no se aplicará."""
    total: dict[int, Decimal] = defaultdict(Decimal)
    hoy = ahora_ecuador().date()
    for cuenta, valor in _posicion_depositos(conn, origen, filas, hoy).items():
        total[cuenta] += valor
    for cuenta, valor in _posicion_creditos(conn, origen, vigentes).items():
        total[cuenta] += valor
    return {c: v for c, v in total.items() if v}


def ejecutar(
    conn: Connection,
    origen: str,
    destino: str,
    *,
    actor: int,
    id_solicitud: int,
) -> tuple[int, int]:
    """Asientos, eventos por elemento y cambio de oficina, en la transacción abierta."""
    filas = cuentas(conn, origen, bloquear=True)
    vigentes = creditos(conn, origen, bloquear=True)
    # Nadie contabiliza entre la lectura del mayor y los asientos (devengo, cobros, corte)
    contabilidad.bloquear_contabilizacion(conn)
    if _corte_pendiente(conn, origen):
        raise problema(
            409, "AGENCIA_CON_OPERACION", f"No se puede reasignar: {_SIN_CORTE}."
        )
    neto = posicion(conn, origen, filas, vigentes)

    clave = f"ORG-TRASPASO:{id_solicitud}"
    # Los dos asientos se compensan: van con la misma hora y el mismo día contable
    ahora = ahora_ecuador()
    id_fecha = fijar_fecha_contable(conn, ahora)
    salida = _asentar(
        conn,
        {c: -v for c, v in neto.items()},
        origen,
        f"{clave}:O",
        actor,
        ahora,
        id_fecha,
    )
    entrada = _asentar(conn, neto, destino, f"{clave}:D", actor, ahora, id_fecha)

    referencia = f"solicitud {id_solicitud}, asientos {salida or '-'}/{entrada or '-'}"
    if filas:
        conn.execute(
            insert(_EVENTO_CUENTA),
            [
                {
                    "IdCuenta": f["IdCuenta"],
                    "TipoEvento": TIPO_EVENTO_CUENTA,
                    "EstadoAnterior": f["Estado"],
                    "EstadoActual": f["Estado"],
                    "Detalle": f"Oficina {origen} a {destino}; saldo {f['Saldo']}; "
                    + referencia,
                    "RealizadoPor": actor,
                    "IdAgencia": origen,
                }
                for f in filas
            ],
        )
        # Antes de mover las cuentas: las tarjetas se localizan por ellas
        conn.execute(
            update(_TARJETA)
            .where(
                _TARJETA.c.IdAgencia == origen,
                _TARJETA.c.IdCuenta.in_(
                    select(_CUENTA.c.IdCuenta).where(*_cuentas_de(origen))
                ),
            )
            .values(IdAgencia=destino)
        )
        conn.execute(
            update(_CUENTA).where(*_cuentas_de(origen)).values(IdAgencia=destino)
        )
    if vigentes:
        conn.execute(
            insert(_EVENTO_CREDITO),
            [
                {
                    "IdCredito": f["IdCredito"],
                    "TipoEvento": "CRE_REASIGNACION",
                    "Detalle": f"Oficina {origen} a {destino}; capital "
                    f"{f['CapitalPendiente']}; " + referencia,
                    "UsuarioID": actor,
                }
                for f in vigentes
            ],
        )
        conn.execute(
            update(_SOLICITUD)
            .where(
                _SOLICITUD.c.IdSolicitud.in_(
                    select(_CREDITO.c.IdSolicitud).where(*_creditos_de(origen))
                )
            )
            .values(IdAgencia=destino)
        )
        conn.execute(
            update(_CREDITO).where(*_creditos_de(origen)).values(IdAgencia=destino)
        )
    return len(filas), len(vigentes)


def exigir_reverso_sin_traspaso(conn: Connection, id_transaccion: int) -> None:
    """Un reverso posterior al traspaso caería en la oficina de origen y la cuenta ya
    está en otra: descuadraría ambas."""
    # Sin historial de cuentas no pudo haber traslado (bases parciales de integración)
    historial = select(func.object_id("Cuentas.CuentaEvento", "U"))
    if conn.execute(historial).scalar() is None:
        return
    consulta = (
        select(_EVENTO_CUENTA.c.FechaEvento, _ASIENTO.c.FechaSistema)
        .select_from(
            _ASIENTO.join(
                _EVENTO_CUENTA,
                (_EVENTO_CUENTA.c.IdAgencia == _ASIENTO.c.IdAgencia)
                & (_EVENTO_CUENTA.c.TipoEvento == TIPO_EVENTO_CUENTA),
            )
        )
        .where(
            _ASIENTO.c.IdTransaccion == id_transaccion,
            _EVENTO_CUENTA.c.IdCuenta.in_(
                select(_TRANSACCION.c.IdCuenta)
                .where(_TRANSACCION.c.IdTransaccion == id_transaccion)
                .union(
                    select(_TRANSACCION.c.IdCuentaDestino).where(
                        _TRANSACCION.c.IdTransaccion == id_transaccion
                    )
                )
            ),
        )
    )
    # FechaEvento es UTC; FechaSistema, hora de Ecuador (UTC-5 sin horario de verano)
    if any(
        evento > operacion + timedelta(hours=5)
        for evento, operacion in conn.execute(consulta).all()
    ):
        raise problema(
            409,
            "OPERACION_DE_OFICINA_TRASPASADA",
            "La cuenta se trasladó de oficina después de esta operación; no se puede "
            "reversar en la anterior.",
        )
