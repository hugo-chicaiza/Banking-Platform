"""PAR-I01: traspaso contable al reasignar una oficina, sobre un mayor en memoria.

No sustituye la prueba en SQL Server: aquí se comprueba qué líneas genera el traspaso y
que el mayor de cada oficina siga cuadrando con sus cuentas y créditos.
"""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.dialects import mssql

from app.modules.contabilidad.asientos import ErrorContable, resolver_lineas
from app.modules.contabilidad.plantillas import _validar_lineas_traspaso
from app.modules.creditos import cartera_mensual
from app.modules.organizacion import traspaso

CAPITAL, RETENIDO, INTERES, CARTERA, POR_COBRAR, PROVISION = 1, 2, 3, 4, 5, 6
CAJA, PUENTE = 8, 9
CONTABLES_DE_CUENTAS = {CAPITAL, RETENIDO, INTERES}
ROLES = {
    CAPITAL: "CAPITAL",
    RETENIDO: "RESTRINGIDO",
    INTERES: "INTERES_POR_PAGAR",
    CARTERA: "CARTERA",
    POR_COBRAR: "INTERES_POR_COBRAR",
    PROVISION: "PROVISION",
}
PLANTILLA = [
    {
        "TipoMovimiento": lado,
        "OrigenCuenta": origen,
        "CodigoRol": None if origen == "FIJA" else "CAPITAL",
        "ComponenteImporte": base,
        "IdCuentaContable": PUENTE if origen == "FIJA" else None,
        "Estado": True,
        "EsImputable": True,
        "CodigoCuenta": "1990",
    }
    for lado, origen, base in (
        ("DEBITO", "PRODUCTO", "PRINCIPAL"),
        ("CREDITO", "FIJA", "PRINCIPAL"),
        ("DEBITO", "FIJA", "TOTAL"),
        ("CREDITO", "CONTRAPRODUCTO", "TOTAL"),
    )
]
ESQUEMA = """
ATTACH DATABASE ':memory:' AS Cuentas;
ATTACH DATABASE ':memory:' AS Credito;
ATTACH DATABASE ':memory:' AS Contabilidad;
ATTACH DATABASE ':memory:' AS Transacciones;
CREATE TABLE Cuentas.Cuenta (IdCuenta, IdSubProducto, IdAgencia, Estado, Saldo);
CREATE TABLE Cuentas.CuentaEvento (IdCuenta, TipoEvento, EstadoAnterior, EstadoActual,
    Detalle, RealizadoPor, IdAgencia, FechaEvento);
CREATE TABLE Cuentas.Retencion (IdRetencion, IdCuenta, Monto, MontoPagado, Estado,
    IdAsiento);
CREATE TABLE Credito.Credito (IdCredito, IdAgencia, IdCuentaDesembolso,
    CapitalPendiente, Estado, FechaDesembolso, IdSolicitud);
CREATE TABLE Credito.CreditoSolicitud (IdSolicitud, IdAgencia);
ATTACH DATABASE ':memory:' AS Tarjeta;
CREATE TABLE Tarjeta.Tarjeta (IdCuenta, IdAgencia);
CREATE TABLE Contabilidad.FechaContable (IdFechaContable, Fecha);
CREATE TABLE Credito.CreditoCorteMensual (Anio, Mes);
CREATE TABLE Credito.CreditoEvento (IdCredito, TipoEvento, Detalle, UsuarioID);
CREATE TABLE Credito.CreditoClasificacion (IdCredito, Anio, Mes,
    ProvisionEjercicio, ProvisionAnteriores);
CREATE TABLE Contabilidad.AsientoContable (IdAsientoContable INTEGER PRIMARY KEY,
    IdAgencia, Estado, IdTransaccion, FechaSistema, Clave);
CREATE TABLE Contabilidad.MovimientosContables (IdAsientoContable, IdCuentaContable,
    IdAgencia, TipoMovimiento, Monto);
CREATE TABLE Contabilidad.CuentaProducto (IdClase, IdCuentaContable);
CREATE TABLE Contabilidad.ClaseCuentaProducto (IdClase, CodigoRol);
CREATE TABLE Contabilidad.CuentasContables (IdCuentaContable, CodigoCuenta);
"""


def _sql(conn: Connection, sql: str, **valores: Any) -> Any:
    return conn.execute(text(sql), valores)


def _asiento(
    conn: Connection,
    agencia: str,
    lineas: list[tuple[int, str, Any]],
    clave: str = "",
) -> int:
    numero = _sql(
        conn,
        "INSERT INTO Contabilidad.AsientoContable (IdAgencia, Estado, Clave)"
        " VALUES (:a, 'CONTABILIZADO', :c)",
        a=agencia,
        c=clave,
    ).lastrowid
    for cuenta, lado, monto in lineas:
        _sql(
            conn,
            "INSERT INTO Contabilidad.MovimientosContables VALUES (:n,:c,:a,:l,:m)",
            n=numero,
            c=cuenta,
            a=agencia,
            l=lado,
            m=float(monto),
        )
    return int(numero)


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch):
    """Oficina 001: cuentas 1 y 2 y un crédito; oficina 002: cuenta 3."""
    motor = create_engine("sqlite:///:memory:")
    with motor.connect() as conn:
        for sentencia in ESQUEMA.split(";"):
            if sentencia.strip():
                _sql(conn, sentencia)
        for cuenta, agencia, saldo in (
            (1, "001", 100),
            (2, "001", 50),
            (3, "002", 200),
        ):
            _sql(
                conn,
                "INSERT INTO Cuentas.Cuenta VALUES (:c, 10, :a, 'Activa', :s)",
                c=cuenta,
                a=agencia,
                s=saldo,
            )
        _sql(conn, "INSERT INTO Cuentas.Retencion VALUES (1,1,20,0,'Activa',99)")
        _sql(
            conn,
            "INSERT INTO Credito.Credito VALUES"
            " (7,'001',1,500,'Vigente','2026-12-10',70)",
        )
        _sql(conn, "INSERT INTO Credito.CreditoSolicitud VALUES (70,'001')")
        _sql(conn, "INSERT INTO Tarjeta.Tarjeta VALUES (1,'001'), (3,'002')")
        _sql(conn, "INSERT INTO Contabilidad.FechaContable VALUES (1,'2026-12-28')")
        for contable, rol in ROLES.items():
            _sql(
                conn,
                "INSERT INTO Contabilidad.ClaseCuentaProducto VALUES (:c, :r)",
                c=contable,
                r=rol,
            )
            _sql(
                conn,
                "INSERT INTO Contabilidad.CuentaProducto VALUES (:c, :c)",
                c=contable,
            )
        for contable in (*ROLES, CAJA, PUENTE):
            _sql(
                conn,
                "INSERT INTO Contabilidad.CuentasContables VALUES (:c, :n)",
                c=contable,
                n=f"C{contable}",
            )
        _asiento(conn, "001", [(CAJA, "DEBITO", 150), (CAPITAL, "CREDITO", 150)])
        _asiento(conn, "001", [(CAPITAL, "DEBITO", 20), (RETENIDO, "CREDITO", 20)])
        _asiento(conn, "001", [(CAJA, "DEBITO", 3), (INTERES, "CREDITO", 3)])
        _asiento(conn, "001", [(CARTERA, "DEBITO", 500), (CAJA, "CREDITO", 500)])
        _asiento(conn, "001", [(POR_COBRAR, "DEBITO", 7), (CAJA, "CREDITO", 7)])
        _asiento(conn, "001", [(CAJA, "DEBITO", 5), (PROVISION, "CREDITO", 5)])
        _asiento(conn, "002", [(CAJA, "DEBITO", 200), (CAPITAL, "CREDITO", 200)])
        conn.commit()

        def generar(conexion: Connection, operacion: Any) -> int:
            previo = _sql(
                conexion,
                "SELECT IdAsientoContable FROM Contabilidad.AsientoContable"
                " WHERE Clave=:c",
                c=operacion.clave_evento,
            ).scalar()
            if previo:
                return previo
            lineas = resolver_lineas(
                PLANTILLA,
                operacion.importes,
                conn=conexion,
                distribuciones=operacion.distribuciones,
            )
            return _asiento(
                conexion,
                operacion.id_agencia,
                [(l["cuenta"], l["lado"], l["monto"]) for l in lineas],
                operacion.clave_evento,
            )

        monkeypatch.setattr(traspaso, "generar_asiento", generar)
        monkeypatch.setattr(
            traspaso.contabilidad, "bloquear_contabilizacion", lambda _: None
        )
        monkeypatch.setattr(
            "app.modules.contabilidad.repository.cuenta_para_plantilla",
            lambda *_: {"Estado": True, "EsImputable": True, "CodigoCuenta": "2101"},
        )
        monkeypatch.setattr(traspaso, "resolver_id_fecha_contable", lambda *_: 1)
        monkeypatch.setattr(traspaso, "fijar_fecha_contable", lambda *_: 1)
        monkeypatch.setattr(
            traspaso, "ahora_ecuador", lambda: datetime(2026, 12, 28, 10)
        )
        monkeypatch.setattr(traspaso, "cuenta_contable", lambda *_: CAPITAL)
        monkeypatch.setattr(
            traspaso.retenciones, "_roles_originales", lambda *_: (CAPITAL, RETENIDO)
        )
        monkeypatch.setattr(traspaso.intereses_repository, "instalado", lambda _: True)
        monkeypatch.setattr(
            traspaso.intereses_repository,
            "pendientes",
            lambda *_: [SimpleNamespace(IdCuenta=2, IdPasivo=INTERES, Contabilizado=3)],
        )
        yield conn


def _mayor(conn: Connection, agencia: str) -> dict[int, Decimal]:
    filas = _sql(
        conn,
        "SELECT IdCuentaContable, SUM(CASE TipoMovimiento WHEN 'DEBITO' THEN Monto"
        " ELSE -Monto END) FROM Contabilidad.MovimientosContables"
        " WHERE IdAgencia=:a GROUP BY IdCuentaContable",
        a=agencia,
    )
    return {c: Decimal(str(round(v, 2))) for c, v in filas if round(v, 2)}


def _operativo(conn: Connection, agencia: str) -> dict[int, Decimal]:
    """Saldo deudor que las cuentas y créditos de la oficina exigen en el mayor."""
    saldos: dict[int, Decimal] = defaultdict(Decimal)
    for cuenta, saldo in _sql(
        conn,
        "SELECT IdCuenta, Saldo FROM Cuentas.Cuenta WHERE IdAgencia=:a",
        a=agencia,
    ).all():
        retenido = 20 if cuenta == 1 else 0
        saldos[CAPITAL] -= Decimal(saldo) - retenido
        saldos[RETENIDO] -= retenido
        saldos[INTERES] -= 3 if cuenta == 2 else 0
    for (capital,) in _sql(
        conn,
        "SELECT CapitalPendiente FROM Credito.Credito WHERE IdAgencia=:a",
        a=agencia,
    ):
        saldos[CARTERA] += Decimal(capital)
        saldos[POR_COBRAR] += 7
        saldos[PROVISION] -= 5
    return {c: v for c, v in saldos.items() if v}


def _sin_caja(mayor: dict[int, Decimal]) -> dict[int, Decimal]:
    return {c: v for c, v in mayor.items() if c not in (CAJA, PUENTE)}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


def _mover(conn: Connection) -> tuple[int, int]:
    return traspaso.ejecutar(conn, "001", "002", actor=4, id_solicitud=31)


def test_traspaso_cuadra_por_oficina_antes_despues_y_tras_un_retiro(
    base: Connection,
) -> None:
    for agencia in ("001", "002"):
        assert _sin_caja(_mayor(base, agencia)) == _operativo(base, agencia)
    assert traspaso.diferencias(base, "001") == []

    assert _mover(base) == (2, 1)

    assert _sin_caja(_mayor(base, "001")) == _operativo(base, "001") == {}
    assert _sin_caja(_mayor(base, "002")) == _operativo(base, "002")
    puente = _mayor(base, "001").get(PUENTE, 0) + _mayor(base, "002").get(PUENTE, 0)
    assert puente == 0
    for numero, debe, haber in _sql(
        base,
        "SELECT IdAsientoContable,"
        " SUM(CASE TipoMovimiento WHEN 'DEBITO' THEN Monto ELSE 0 END),"
        " SUM(CASE TipoMovimiento WHEN 'CREDITO' THEN Monto ELSE 0 END)"
        " FROM Contabilidad.MovimientosContables GROUP BY IdAsientoContable",
    ):
        assert round(debe, 2) == round(haber, 2), numero
    eventos = _sql(base, "SELECT IdCuenta, IdAgencia FROM Cuentas.CuentaEvento")
    assert eventos.all() == [(1, "001"), (2, "001")]
    creditos = _sql(base, "SELECT IdCredito, TipoEvento FROM Credito.CreditoEvento")
    assert creditos.all() == [(7, "CRE_REASIGNACION")]

    # Retiro de 30 de una cuenta trasladada, ya en la oficina de destino
    _sql(base, "UPDATE Cuentas.Cuenta SET Saldo=Saldo-30 WHERE IdCuenta=1")
    _asiento(base, "002", [(CAPITAL, "DEBITO", 30), (CAJA, "CREDITO", 30)])
    assert _sin_caja(_mayor(base, "002")) == _operativo(base, "002")


def test_los_dos_asientos_del_traspaso_van_en_el_mismo_dia(
    base: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Si el día se cierra en medio, un asiento en cada fecha descuadraría las dos
    dias = iter((331, 332))
    monkeypatch.setattr(traspaso, "fijar_fecha_contable", lambda *_: next(dias))
    generar = traspaso.generar_asiento
    asentados: list[tuple[int, datetime]] = []

    def registrar(conn: Connection, operacion: Any) -> int:
        asentados.append((operacion.id_fecha_contable, operacion.fecha_hora))
        return generar(conn, operacion)

    monkeypatch.setattr(traspaso, "generar_asiento", registrar)

    _mover(base)

    assert asentados == [(331, datetime(2026, 12, 28, 10))] * 2


def test_tarjetas_y_solicitudes_siguen_a_lo_reasignado(base: Connection) -> None:
    _mover(base)
    tarjetas = _sql(base, "SELECT IdAgencia FROM Tarjeta.Tarjeta").all()
    assert [a for (a,) in tarjetas] == ["002", "002"]
    solicitud = _sql(base, "SELECT IdAgencia FROM Credito.CreditoSolicitud").scalar()
    assert solicitud == "002"


def test_cancelado_con_provision_viaja_y_el_corte_sigue_conciliando(
    base: Connection,
) -> None:
    """Crédito 8 pagado este mes: su provisión sigue hasta el cierre de mes. El 9 ya
    la liberó y se queda."""
    for credito in (8, 9):
        _sql(
            base,
            "INSERT INTO Credito.Credito VALUES"
            " (:c,'001',1,0,'Cancelado','2026-12-01',:c)",
            c=credito,
        )
    for credito, mes, saldo in ((7, 11, 5), (8, 11, 4), (9, 10, 6), (9, 11, 0)):
        _sql(
            base,
            "INSERT INTO Credito.CreditoClasificacion VALUES (:c,2026,:m,:s,0)",
            c=credito,
            m=mes,
            s=saldo,
        )
    _asiento(base, "001", [(CAJA, "DEBITO", 4), (PROVISION, "CREDITO", 4)])
    _conciliar(base, {7: 5, 8: 4})

    assert _mover(base) == (2, 2)

    _conciliar(base, {7: 5, 8: 4})
    oficinas = _sql(base, "SELECT IdCredito, IdAgencia FROM Credito.Credito").all()
    assert dict(oficinas) == {7: "002", 8: "002", 9: "001"}


def _conciliar(conn: Connection, subledger: dict[int, int]) -> None:
    """El `_conciliar_provision` real del corte mensual, sobre el mayor en memoria."""
    agencias = dict(
        _sql(conn, "SELECT IdCredito, IdAgencia FROM Credito.Credito").all()
    )
    por_oficina: dict[str, Decimal] = defaultdict(Decimal)
    for credito, saldo in subledger.items():
        por_oficina[agencias[credito]] += saldo
    reporte = [
        SimpleNamespace(IdCuentaProvision=PROVISION, Agencia=a, Saldo=s)
        for a, s in por_oficina.items()
    ]
    libros = [
        SimpleNamespace(IdCuentaContable=PROVISION, Agencia=a, Saldo=-v)
        for a in ("001", "002")
        for c, v in _mayor(conn, a).items()
        if c == PROVISION
    ]
    respuestas = iter([reporte, libros])
    falso = MagicMock()
    falso.execute.return_value.all.side_effect = lambda: next(respuestas)
    cartera_mensual._conciliar_provision(falso, date(2026, 12, 31))


def test_el_mayor_se_lee_con_la_contabilizacion_ya_bloqueada(
    base: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un devengo que entra justo antes del bloqueo se traslada; después del bloqueo
    no puede entrar ninguno."""
    orden: list[str] = []
    cuentas, creditos = traspaso.cuentas, traspaso.creditos
    posicion = traspaso.posicion

    def bloquear(conn: Connection) -> None:
        orden.append("contabilidad")
        _asiento(conn, "001", [(POR_COBRAR, "DEBITO", 2), (CAJA, "CREDITO", 2)])

    def anotar(nombre: str, funcion: Any) -> Any:
        def envuelta(*args: Any, **kwargs: Any) -> Any:
            orden.append(nombre)
            return funcion(*args, **kwargs)

        return envuelta

    monkeypatch.setattr(traspaso.contabilidad, "bloquear_contabilizacion", bloquear)
    monkeypatch.setattr(traspaso, "cuentas", anotar("cuentas", cuentas))
    monkeypatch.setattr(traspaso, "creditos", anotar("creditos", creditos))
    monkeypatch.setattr(traspaso, "posicion", anotar("posicion", posicion))
    _mover(base)
    assert orden == ["cuentas", "creditos", "contabilidad", "posicion"]
    assert _sin_caja(_mayor(base, "001")) == {}


def test_el_corte_se_exige_segun_la_fecha_contable(base: Connection) -> None:
    """Calendario en diciembre pero el asiento cae en enero: falta el corte de
    diciembre, aunque el de noviembre exista."""
    _sql(base, "INSERT INTO Credito.CreditoCorteMensual VALUES (2026,11)")
    assert traspaso.bloqueos(base, "001") == []
    _sql(base, "UPDATE Contabilidad.FechaContable SET Fecha='2027-01-02'")
    assert traspaso.bloqueos(base, "001") == [
        "corte de cartera del mes anterior pendiente"
    ]
    with pytest.raises(HTTPException) as error:
        _mover(base)
    assert _codigo(error) == "AGENCIA_CON_OPERACION"


def test_cancelado_despues_del_cierre_sin_corte_tambien_detiene(
    base: Connection,
) -> None:
    """Tenía capital al 30/11, se pagó en diciembre y nunca se calificó: el corte
    pendiente le crearía provisión en la oficina donde quede."""
    _sql(base, "DELETE FROM Credito.Credito")
    _sql(
        base,
        "INSERT INTO Credito.Credito VALUES (8,'001',1,0,'Cancelado','2026-11-02',80)",
    )
    assert traspaso.creditos(base, "001") == []
    with pytest.raises(HTTPException) as error:
        _mover(base)
    assert _codigo(error) == "AGENCIA_CON_OPERACION"


def test_reintento_no_duplica(base: Connection) -> None:
    _mover(base)
    antes = _mayor(base, "002")
    assert _mover(base) == (0, 0)
    assert _mayor(base, "002") == antes


def test_la_diferencia_por_otra_oficina_se_conserva_y_se_informa(
    base: Connection,
) -> None:
    """Depósito de 10 en la oficina 002 para una cuenta de la 001."""
    _sql(base, "UPDATE Cuentas.Cuenta SET Saldo=Saldo+10 WHERE IdCuenta=1")
    _asiento(base, "002", [(CAJA, "DEBITO", 10), (CAPITAL, "CREDITO", 10)])
    previa = [{"codigo_cuenta": "C1", "importe": Decimal(10)}]
    assert traspaso.diferencias(base, "001") == previa
    _mover(base)
    assert traspaso.diferencias(base, "001") == previa
    total = _sin_caja(_mayor(base, "001"))[CAPITAL] + _mayor(base, "002")[CAPITAL]
    assert total == sum(
        _operativo(base, a).get(CAPITAL, Decimal(0)) for a in ("001", "002")
    )


@pytest.mark.parametrize(
    ("fallo", "codigo"),
    [
        (ErrorContable("Período cerrado."), "CONTABILIZACION_TRASPASO_RECHAZADA"),
        (
            HTTPException(409, {"code": "PLANTILLA_NO_DEFINIDA"}),
            "PLANTILLA_NO_DEFINIDA",
        ),
    ],
)
def test_sin_contabilidad_no_se_mueve_nada(
    base: Connection,
    monkeypatch: pytest.MonkeyPatch,
    fallo: Exception,
    codigo: str,
) -> None:
    def rechazar(*_: Any) -> int:
        raise fallo

    monkeypatch.setattr(traspaso, "generar_asiento", rechazar)
    with pytest.raises(HTTPException) as error:
        _mover(base)
    assert _codigo(error) == codigo
    base.rollback()
    assert _operativo(base, "001")[CARTERA] == 500


def test_cartera_que_no_concilia_se_rechaza(base: Connection) -> None:
    _sql(base, "UPDATE Credito.Credito SET CapitalPendiente=499")
    with pytest.raises(HTTPException) as error:
        _mover(base)
    assert _codigo(error) == "CARTERA_NO_CONCILIADA"


def test_bloqueos_por_credito_cruzado_y_calificacion_pendiente(
    base: Connection,
) -> None:
    assert traspaso.bloqueos(base, "001") == []
    _sql(base, "UPDATE Credito.Credito SET IdCuentaDesembolso=3")
    _sql(base, "UPDATE Credito.Credito SET FechaDesembolso='2026-11-02'")
    assert len(traspaso.bloqueos(base, "001")) == 2


def test_reverso_anterior_al_traspaso_se_rechaza(base: Connection) -> None:
    _sql(
        base,
        "CREATE TABLE Transacciones.Transaccion (IdTransaccion, IdCuenta,"
        " IdCuentaDestino)",
    )
    for numero, agencia in ((1, "001"), (2, "003")):
        _sql(
            base,
            "INSERT INTO Transacciones.Transaccion VALUES (:n, 1, NULL)",
            n=numero,
        )
        _sql(
            base,
            "INSERT INTO Contabilidad.AsientoContable (IdAgencia, IdTransaccion,"
            " FechaSistema) VALUES (:a, :n, '2026-12-28 09:00:00.000000')",
            a=agencia,
            n=numero,
        )
    dbapi = base.connection.dbapi_connection
    assert dbapi is not None
    dbapi.create_function("object_id", 2, lambda *_: 1)
    traspaso.exigir_reverso_sin_traspaso(base, 1)
    _sql(
        base,
        "INSERT INTO Cuentas.CuentaEvento (IdCuenta, TipoEvento, IdAgencia,"
        " FechaEvento) VALUES (1, :t, '001', '2026-12-28 15:00:00.000000')",
        t=traspaso.TIPO_EVENTO_CUENTA,
    )
    with pytest.raises(HTTPException) as error:
        _fechas(base, 1)
    assert _codigo(error) == "OPERACION_DE_OFICINA_TRASPASADA"
    _fechas(base, 2)  # hecha en una tercera oficina: se permite


def _fechas(conn: Connection, transaccion: int) -> None:
    """SQLite devuelve las fechas como texto: se convierten antes de comparar."""
    ejecutar = conn.execute

    def con_fechas(sentencia: Any, *args: Any) -> Any:
        if "object_id" in str(sentencia):
            return ejecutar(sentencia, *args)
        filas = [
            tuple(datetime.fromisoformat(v) for v in fila)
            for fila in ejecutar(sentencia, *args)
        ]
        return SimpleNamespace(all=lambda: filas)

    conn.execute = con_fechas  # type: ignore[method-assign]
    try:
        traspaso.exigir_reverso_sin_traspaso(conn, transaccion)
    finally:
        conn.execute = ejecutar  # type: ignore[method-assign]


def test_plantilla_de_traspaso_exige_una_sola_cuenta_puente() -> None:
    _validar_lineas_traspaso(PLANTILLA)
    otra = [dict(l) for l in PLANTILLA]
    otra[2]["IdCuentaContable"] = CAJA
    with pytest.raises(HTTPException) as error:
        _validar_lineas_traspaso(otra)
    assert _codigo(error) == "MATRIZ_TRASPASO_INVALIDA"


def test_las_escrituras_del_traspaso_son_tsql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentencias: list[str] = []
    conn = MagicMock()
    conn.execute = lambda s, *_: sentencias.append(
        str(s.compile(dialect=mssql.dialect()))
    )
    monkeypatch.setattr(
        traspaso,
        "cuentas",
        lambda *_, **__: [{"IdCuenta": 1, "Estado": "Activa", "Saldo": 1}],
    )
    monkeypatch.setattr(
        traspaso,
        "creditos",
        lambda *_, **__: [{"IdCredito": 7, "CapitalPendiente": 1}],
    )
    monkeypatch.setattr(traspaso.contabilidad, "bloquear_contabilizacion", len)
    monkeypatch.setattr(traspaso, "_corte_pendiente", lambda *_: False)
    monkeypatch.setattr(traspaso, "posicion", lambda *_: {})
    monkeypatch.setattr(traspaso, "fijar_fecha_contable", lambda *_: 1)
    traspaso.ejecutar(conn, "001", "002", actor=4, id_solicitud=31)
    cambios = [s.split(" SET ")[0] for s in sentencias if s.startswith("UPDATE")]
    assert cambios == [
        "UPDATE [Tarjeta].[Tarjeta]",
        "UPDATE [Cuentas].[Cuenta]",
        "UPDATE [Credito].[CreditoSolicitud]",
        "UPDATE [Credito].[Credito]",
    ]


def test_las_consultas_son_tsql_y_no_listan_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Miles de cuentas: ningún parámetro por fila (límite de 2100) ni comparación
    de booleanos, que SQL Server no admite."""
    filas = [{"IdCuenta": n, "IdSubProducto": 10, "Saldo": 1} for n in range(3000)]
    consultas: list[str] = []
    parametros: list[int] = []

    def ejecutar(sentencia: Any, *args: Any) -> MagicMock:
        compilada = sentencia.compile(
            dialect=mssql.dialect(), compile_kwargs={"render_postcompile": True}
        )
        consultas.append(str(compilada))
        parametros.append(len(compilada.params))
        respuesta = MagicMock()
        respuesta.mappings.return_value = []
        respuesta.all.return_value = []
        respuesta.scalar_one.return_value = 0
        return respuesta

    conn = MagicMock()
    conn.execute = ejecutar
    monkeypatch.setattr(traspaso, "cuenta_contable", lambda *_: CAPITAL)
    monkeypatch.setattr(traspaso.intereses_repository, "instalado", lambda _: False)
    monkeypatch.setattr(traspaso, "_fecha_contable", lambda _: date(2026, 12, 28))
    traspaso._posicion_depositos(conn, "001", filas, date(2026, 12, 28))
    traspaso.bloqueos(conn, "001")
    traspaso.cuentas(conn, "001")
    assert "UPDLOCK" not in consultas[-1]
    traspaso.cuentas(conn, "001", bloquear=True)
    assert "UPDLOCK" in consultas[-1]
    assert max(parametros) < 20
    assert not any(") != (" in c or ") = (" in c for c in consultas)


def test_reverso_en_base_sin_historial_de_cuentas_no_consulta_nada_mas() -> None:
    """La base parcial de la matriz E4-01 no tiene Cuentas.CuentaEvento."""
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = None
    traspaso.exigir_reverso_sin_traspaso(conn, 1)
    assert conn.execute.call_count == 1
    sentencia = conn.execute.call_args.args[0]
    assert "object_id(" in str(sentencia.compile(dialect=mssql.dialect())).lower()
