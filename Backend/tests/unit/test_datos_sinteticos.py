"""Generador de datos sintéticos (AIS-I08.1), sin SQL Server."""

from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, create_autospec

import pytest
from fastapi import HTTPException
from sqlalchemy import TextClause, create_engine, event, select, text

from app.modules.clientes.service import validar_cedula_ecuatoriana
from app.modules.productos.numeracion_formato import formar_numero
from app.modules.productos.numeracion_schemas import ReglaEntrada
from scripts import datos_sinteticos as d
from scripts.datos_entidad import ErrorDatos

CONFIRMADO = {
    "cooperativa": ("srv", "coop_desechable"),
    "seguridad": ("srv", "seg_desechable"),
}


class Motor:
    def __init__(self, **bases: tuple[str, str, bool]) -> None:
        self.bases = bases

    def base(self, conn: str) -> tuple[str, str, bool]:
        return self.bases[conn]


def _motor(**cambios: tuple[str, str, bool]) -> Any:
    bases = {b: (*CONFIRMADO[b], True) for b in CONFIRMADO}
    return Motor(**{**bases, **cambios})


@pytest.fixture
def motores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        d,
        "get_engine",
        lambda base: SimpleNamespace(connect=lambda: nullcontext(base)),
    )


@pytest.mark.usefixtures("motores")
def test_destino_confirmado_y_marcado() -> None:
    d.verificar_destino(CONFIRMADO, _motor())


@pytest.mark.usefixtures("motores")
@pytest.mark.parametrize("base", ["cooperativa", "seguridad"])
@pytest.mark.parametrize(
    ("servidor", "nombre", "marcada"),
    [("otro", None, True), ("srv", "otra_desechable", True), ("srv", None, False)],
)
def test_destino_rechazado(
    base: str, servidor: str, nombre: str | None, marcada: bool
) -> None:
    real = nombre or CONFIRMADO[base][1]
    with pytest.raises(ErrorDatos):
        d.verificar_destino(CONFIRMADO, _motor(**{base: (servidor, real, marcada)}))


def test_sin_destino_valido_no_se_escribe(monkeypatch: pytest.MonkeyPatch) -> None:
    def negar(_: object) -> None:
        raise ErrorDatos("no")

    def escritura(*_: object, **__: object) -> None:
        pytest.fail("no debe escribir")

    monkeypatch.setattr(d, "verificar_destino", negar)
    monkeypatch.setattr(d, "verificar_requisitos", escritura)
    for nombre in ("registrar_entidad_b", "sembrar", "poblar"):
        monkeypatch.setattr(d, nombre, escritura)
    orden = [
        f"--confirmar-{tipo}-{base}=x"
        for base in CONFIRMADO
        for tipo in ("servidor", "base")
    ]
    assert d.main(orden) == 1


def test_la_orden_exige_las_cuatro_confirmaciones() -> None:
    with pytest.raises(SystemExit):
        d.main(["--confirmar-base-cooperativa=x"])


def test_identidades_ficticias_y_coincidentes() -> None:
    una = [d.datos_socio(1, i, 1, "ECU") for i in range(1, d.SOCIOS + 1)]
    otra = [d.datos_socio(2, i, 1, "ECU") for i in range(1, d.SOCIOS + 1)]
    numeros = [s.identificacion for s in una]
    assert numeros == [s.identificacion for s in otra]
    assert len(set(numeros)) == d.SOCIOS == 20
    for socio in una:
        assert socio.tipo_documento == "P"
        assert not socio.identificacion.isdigit()
        assert not validar_cedula_ecuatoriana(socio.identificacion)[0]
        assert str(socio.email).endswith("@ejemplo.invalid")
    # Ninguna provincia empieza en 99
    assert d.RUC_B.startswith("99") and len(d.RUC_B) == 13


@pytest.mark.parametrize("minimo", [Decimal(0), Decimal("500.00")])
def test_plan_cuadra_y_no_queda_en_negativo(minimo: Decimal) -> None:
    plan = d.plan_movimientos(2, 7, minimo)
    assert plan == d.plan_movimientos(2, 7, minimo)
    assert plan[0].naturaleza == "C" and plan[0].monto >= minimo
    saldo = Decimal(0)
    for m in plan:
        saldo += m.monto if m.naturaleza == "C" else -m.monto
        assert saldo >= 0
        assert m.monto == m.monto.quantize(Decimal("0.01"))
    claves = {
        m.clave
        for e in (1, 2)
        for i in range(1, 21)
        for m in d.plan_movimientos(e, i, minimo)
    }
    assert len(claves) == 2 * 20 * 3


@pytest.mark.parametrize(
    ("agencia", "verificador"), [(False, "NINGUNO"), (True, "MODULO_10")]
)
def test_consecutivo_de_un_numero(agencia: bool, verificador: str) -> None:
    regla = ReglaEntrada.model_validate(
        {
            "prefijo": "22",
            "incluye_agencia": agencia,
            "longitud_secuencia": 6,
            "algoritmo_verificador": verificador,
        }
    )
    numero = formar_numero(regla, 41, "001")
    assert d.secuencia_de(regla, numero, "001") == 41
    with pytest.raises(ErrorDatos):
        d.secuencia_de(regla, "99" + numero[2:], "001")


def test_registro_de_la_segunda_entidad_es_repetible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    motor = create_engine("sqlite://")
    event.listen(
        motor,
        "connect",
        lambda c, _: c.execute("ATTACH ':memory:' AS Organizacion"),
    )
    with motor.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE Organizacion.Entidad "
                "(IdEntidad int PRIMARY KEY, Nombre text, RUC text, Estado text)"
            )
        )
    monkeypatch.setattr(d, "get_engine", lambda _: motor)

    d.registrar_entidad_b()
    d.registrar_entidad_b()

    with motor.connect() as conn:
        assert conn.execute(select(d._REGISTRO)).all() == [
            (d.ENTIDAD_B, d.NOMBRE_B, d.RUC_B, "A")
        ]


def test_repeticion_no_crea_socios_ni_evalua(monkeypatch: pytest.MonkeyPatch) -> None:
    def escritura(*_: object, **__: object) -> None:
        pytest.fail("no debe escribir")

    monkeypatch.setattr(
        d.clientes_repo,
        "obtener_cliente_por_identificacion",
        lambda *_: {"id_cliente": 9, "estado": "Activo"},
    )
    monkeypatch.setattr(d.clientes_service, "registrar_cliente", escritura)
    monkeypatch.setattr(d.clientes_service, "registrar_evaluacion_riesgo", escritura)
    conn: Any = SimpleNamespace(commit=lambda: None)
    assert d.asegurar_socio(conn, 1, 3, ("001", 1, "ECU"), 5) == 9


def test_repeticion_no_abre_cuentas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "_cuenta_de", lambda *_: (4, "220000001"))
    monkeypatch.setattr(
        d.cuentas_service,
        "abrir_cuenta_pendiente",
        lambda *_, **__: pytest.fail("no debe abrir"),
    )
    conn: Any = SimpleNamespace(commit=lambda: None)
    assert d.asegurar_cuenta(conn, 2, 9, 1, "001", 5, "220000001") == (4, "220000001")
    with pytest.raises(ErrorDatos):
        d.asegurar_cuenta(conn, 2, 9, 1, "001", 5, "220000002")


def test_repeticion_no_duplica_movimientos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d.catalogo_operacion, "id_canal", lambda *_: 1)
    monkeypatch.setattr(d.transacciones_repo, "buscar_por_clave", lambda *_: {"x": 1})
    monkeypatch.setattr(
        d.nucleo, "registrar_operacion", lambda *_: pytest.fail("no debe registrar")
    )
    conn: Any = SimpleNamespace(begin=nullcontext)
    movimiento = d.plan_movimientos(1, 1, Decimal(0))[0]
    assert d.registrar_movimiento(conn, movimiento, 1, ("001", 1, "ECU"), 5) is False


@pytest.mark.parametrize(("ultimo", "avanza"), [(0, True), (40, True), (41, False)])
def test_contador_solo_avanza(
    monkeypatch: pytest.MonkeyPatch, ultimo: int, avanza: bool
) -> None:
    regla = {
        "Prefijo": "22",
        "IncluyeAgencia": False,
        "LongitudSecuencia": 6,
        "AlgoritmoVerificador": "NINGUNO",
        "IdReglaSecuencia": None,
        "IdReglaNumeracion": 7,
    }
    monkeypatch.setattr(d.numeracion, "vigente", lambda *_: regla)
    motor = create_engine("sqlite://")
    event.listen(
        motor,
        "connect",
        lambda c, _: c.execute("ATTACH ':memory:' AS ProductosFinancieros"),
    )
    with motor.connect() as conn:
        conn.execute(
            text(
                "CREATE TABLE ProductosFinancieros.SecuenciaCuenta "
                "(IdReglaNumeracion int, UltimoNumero int)"
            )
        )
        conn.execute(
            text("INSERT INTO ProductosFinancieros.SecuenciaCuenta VALUES (7, :u)"),
            {"u": ultimo},
        )
        if avanza:
            d.preparar_numero(conn, 1, "22000041", "001")
            assert conn.execute(select(d._SECUENCIA.c.UltimoNumero)).scalar_one() == 40
        else:
            with pytest.raises(ErrorDatos):
                d.preparar_numero(conn, 1, "22000041", "001")


def _tabla(esquema: str) -> dict[str, str]:
    return {"esquema": esquema, "tabla": "T", "grupo": "Propia", "tipo": "smallint"}


def _predicados(esquema: str, activa: bool = True) -> list[dict[str, Any]]:
    return [
        {
            "esquema": esquema,
            "tabla": "T",
            "politica": f"Entidad_{esquema}",
            "activa": activa,
            "clase": clase,
            "operacion": None,
            "definicion": f"([Aislamiento].[{funcion}]([IdEntidad]))",
        }
        for clase, funcion in (
            ("FILTER", "fn_Filtro"),
            ("BLOCK", "fn_Bloqueo"),
        )
    ]


class Catalogo:
    """Conexión falsa: catálogo de una base y conteos de la sonda."""

    def __init__(self, predicados: list, ajenas: int = 0, propias: int = 1) -> None:
        self.predicados = predicados
        self.conteos = iter([propias, ajenas])

    def execute(self, consulta: object) -> Any:
        if consulta is d.TABLAS_SQL:
            filas: list = [_tabla("Clientes"), _tabla("Cuentas")]
        elif consulta is d._PREDICADOS_SQL:
            filas = self.predicados
        else:
            return SimpleNamespace(scalar_one=lambda: next(self.conteos))
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: filas))


def _completas() -> list[dict[str, Any]]:
    return _predicados("Clientes") + _predicados("Cuentas")


@pytest.mark.parametrize("base", ["cooperativa", "seguridad"])
@pytest.mark.parametrize(
    "falla",
    [
        {"predicados": _predicados("Clientes")},
        {"predicados": _predicados("Clientes") + _predicados("Cuentas", False)},
        {"predicados": _completas(), "ajenas": 2},
        {"predicados": _completas(), "propias": 0},
        None,
    ],
    ids=["sin-politica", "apagada", "login-exento", "no-ve-nada", "correcta"],
)
def test_exige_aislamiento_en_todos_los_esquemas(
    monkeypatch: pytest.MonkeyPatch, base: str, falla: dict[str, Any] | None
) -> None:
    def motor(nombre: str) -> Any:
        datos: dict[str, Any] = {"predicados": _completas()}
        if falla and nombre == base:
            datos = falla
        conn = Catalogo(**datos)
        return SimpleNamespace(connect=lambda: nullcontext(conn))

    monkeypatch.setattr(d, "get_engine", motor)
    if falla is None:
        d.verificar_politicas()
    else:
        with pytest.raises(ErrorDatos, match=base):
            d.verificar_politicas()


def _sqlite(*esquemas: str) -> Any:
    motor = create_engine("sqlite://")

    def adjuntar(conexion: Any, _: object) -> None:
        for esquema in esquemas:
            conexion.execute(f"ATTACH ':memory:' AS {esquema}")

    event.listen(motor, "connect", adjuntar)
    return motor


@pytest.mark.parametrize(
    ("registro", "perfil", "valida"),
    [
        (None, None, True),
        ((d.NOMBRE_B, d.RUC_B), None, True),
        ((d.NOMBRE_B, d.RUC_B), (d.NOMBRE_B, d.RUC_B), True),
        (("Otra", d.RUC_B), None, False),
        ((d.NOMBRE_B, "1"), None, False),
        ((d.NOMBRE_B, d.RUC_B), ("Otra", "1"), False),
        (None, ("Otra", "1"), False),
    ],
)
def test_no_toca_una_entidad_ajena(
    monkeypatch: pytest.MonkeyPatch,
    registro: tuple[str, str] | None,
    perfil: tuple[str, str] | None,
    valida: bool,
) -> None:
    motores = {}
    for base, columna, fila in (
        ("seguridad", "Nombre", registro),
        ("cooperativa", "RazonSocial", perfil),
    ):
        motores[base] = _sqlite("Organizacion")
        with motores[base].begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE Organizacion.Entidad "
                    f"(IdEntidad int, {columna} text, RUC text)"
                )
            )
            if fila:
                conn.execute(
                    text("INSERT INTO Organizacion.Entidad VALUES (2, :n, :r)"),
                    {"n": fila[0], "r": fila[1]},
                )
    monkeypatch.setattr(d, "get_engine", motores.__getitem__)
    if valida:
        d.verificar_entidad_b()
    else:
        with pytest.raises(ErrorDatos, match="no es la sintética"):
            d.verificar_entidad_b()


@pytest.mark.parametrize("presente", [True, False])
def test_exige_la_migracion(monkeypatch: pytest.MonkeyPatch, presente: bool) -> None:
    fila = ("CK_Entidad_UnaFila",) if presente else None
    conn = SimpleNamespace(execute=lambda _: SimpleNamespace(first=lambda: fila))
    motor = SimpleNamespace(connect=lambda: nullcontext(conn))
    monkeypatch.setattr(d, "get_engine", lambda _: motor)
    if presente:
        with pytest.raises(ErrorDatos, match="202612281000"):
            d.verificar_migracion()
    else:
        d.verificar_migracion()


@pytest.mark.parametrize(
    "requisito",
    [
        "verificar_politicas",
        "verificar_migracion",
        "verificar_entidad_b",
        "actor_sistema",
    ],
)
def test_sin_un_requisito_no_se_escribe(
    monkeypatch: pytest.MonkeyPatch, requisito: str
) -> None:
    def negar() -> None:
        raise ErrorDatos("no")

    for nombre in (
        "verificar_destino",
        "verificar_politicas",
        "verificar_migracion",
        "verificar_entidad_b",
        "actor_sistema",
    ):
        monkeypatch.setattr(d, nombre, lambda *_: 1)
    monkeypatch.setattr(d, requisito, negar)
    for nombre in ("registrar_entidad_b", "sembrar", "poblar"):
        monkeypatch.setattr(d, nombre, lambda *_, **__: pytest.fail("escribe"))
    with pytest.raises(ErrorDatos):
        d.generar(CONFIRMADO)


@pytest.mark.parametrize(
    ("alterar", "cuadra"),
    [
        (None, True),
        (
            "UPDATE Contabilidad.MovimientosContables SET Monto = 1 WHERE rowid = 1",
            False,
        ),
        ("UPDATE Contabilidad.MovimientosContables SET Monto = 1", False),
        (
            "UPDATE Contabilidad.AsientoContable SET Estado = 'BORRADOR' WHERE rowid = 1",
            False,
        ),
        ("DELETE FROM Cuentas.MovimientoTransaccion WHERE rowid = 1", False),
    ],
    ids=["cuadrado", "un-lado", "ambos-lados", "sin-contabilizar", "falta-movimiento"],
)
def test_asientos_contra_movimientos(alterar: str | None, cuadra: bool) -> None:
    motor = _sqlite("Cuentas", "Transacciones", "Contabilidad")
    with motor.connect() as conn:
        for ddl in (
            (
                "Cuentas.MovimientoTransaccion (IdCuenta int, IdTransaccion int, "
                "TipoMovimiento text, Monto int)"
            ),
            (
                "Transacciones.Transaccion (IdEntidad int, IdTransaccion int, "
                "ClaveIdempotencia text)"
            ),
            "Contabilidad.AsientoContable (IdAsientoContable int, Estado text)",
            (
                "Contabilidad.MovimientosContables (IdAsientoContable int, "
                "IdTransaccion int, TipoMovimiento text, Monto int)"
            ),
        ):
            conn.execute(text(f"CREATE TABLE {ddl}"))
        for t in range(1, d.SOCIOS * 3 + 1):
            for sql in (
                "INSERT INTO Cuentas.MovimientoTransaccion VALUES (1, :t, 'C', 10)",
                "INSERT INTO Transacciones.Transaccion VALUES (2, :t, 'sint:e2:' || :t)",
                "INSERT INTO Contabilidad.AsientoContable VALUES (:t, 'CONTABILIZADO')",
                (
                    "INSERT INTO Contabilidad.MovimientosContables "
                    "VALUES (:t, :t, 'DEBITO', 10), (:t, :t, 'CREDITO', 10)"
                ),
            ):
                conn.execute(text(sql), {"t": t})
        if alterar:
            conn.execute(text(alterar))
        if cuadra:
            d.verificar_asientos(conn, 2)
        else:
            with pytest.raises(ErrorDatos):
                d.verificar_asientos(conn, 2)


def test_abre_la_cuenta_con_el_contrato_real(monkeypatch: pytest.MonkeyPatch) -> None:
    """El esquema solo admite los nombres del JSON."""
    abrir = MagicMock()
    abrir.return_value.id_cuenta = 4
    abrir.return_value.numero_cuenta = "220000001"
    monkeypatch.setattr(d.cuentas_service, "abrir_cuenta_pendiente", abrir)
    monkeypatch.setattr(d, "_cuenta_de", lambda *_: None)
    assert d.asegurar_cuenta(MagicMock(), 1, 9, 3, "001", 5, None) == (4, "220000001")
    payload = abrir.call_args.args[1]
    assert (payload.id_cliente, payload.id_sub_producto) == (9, 3)


@pytest.mark.parametrize("apto", [True, False])
def test_elige_un_subproducto_que_pueda_abrir_y_contabilizar(
    monkeypatch: pytest.MonkeyPatch, apto: bool
) -> None:
    monkeypatch.setattr(d, "_cuenta_de", lambda *_: None)
    monkeypatch.setattr(d.numeracion, "vigente", lambda *_: {})
    monkeypatch.setattr(
        d.productos_service, "condiciones_vigentes", lambda *_: {"x": 1}
    )
    monkeypatch.setattr(d.productos_service, "cliente_elegible", lambda *_: (True, []))

    def cuenta(conn, id_sub, rol, fecha):
        if id_sub == 1 or not apto:
            raise HTTPException(422, {"code": "ROL_SIN_CUENTA", "message": "no"})
        return 7

    monkeypatch.setattr(d, "cuenta_contable", cuenta)
    conn = MagicMock()
    conn.execute.return_value = [(1, "A", "Ahorro"), (2, "B", "Ahorro")]
    if apto:
        assert d.elegir_subproducto(conn, 1, 9, None) == (2, "B")
        return
    with pytest.raises(d.ErrorDatos, match="subproducto 2: ROL_SIN_CUENTA"):
        d.elegir_subproducto(conn, 1, 9, None)


@pytest.mark.parametrize(
    "tipo,naturaleza,evento",
    [("Deposito", "C", "CAJA_DEPOSITO"), ("Retiro", "D", "RET_EFECTIVO_CAJA")],
)
def test_un_movimiento_enlaza_todos_los_parametros(
    monkeypatch: pytest.MonkeyPatch, tipo: str, naturaleza: str, evento: str
) -> None:
    """Con el insert, el núcleo y la contabilización reales: solo se simulan las
    lecturas, el procedimiento de saldo y el motor de asientos."""
    ventanilla = d.contabilidad_ventanilla
    monkeypatch.setattr(d.catalogo_operacion, "id_canal", lambda *_: 3)
    catalogo = ventanilla.ConfiguracionCanal("210000", "A", "B", "VEN")
    for objeto, nombre, valor in (
        (d.transacciones_repo, "buscar_por_clave", None),
        (ventanilla, "configuracion_canal", catalogo),
        (d, "resolver_id_fecha_contable", 8),
        (d, "bloquear_numeracion", True),
        (d, "numerar_transaccion", MagicMock()),
        (d.cuentas_service, "activar_si_corresponde", True),
        (d.transacciones_repo, "aplicar_movimiento_cuenta", 1),
        (ventanilla, "obtener_por_id", {"fecha": date(2026, 12, 28)}),
        (ventanilla, "cuenta_contable", 7),
    ):
        falso = create_autospec(getattr(objeto, nombre), return_value=valor)
        monkeypatch.setattr(objeto, nombre, falso)
    asiento = create_autospec(ventanilla.generar_asiento, return_value=5)
    monkeypatch.setattr(ventanilla, "generar_asiento", asiento)
    sentencias: list[str] = []

    def execute(sentencia: Any, parametros: Any = None) -> Any:
        if isinstance(sentencia, TextClause):
            faltan = set(sentencia.compile().params) - set(parametros or {})
            assert not faltan, faltan
        sentencias.append(str(sentencia))
        resultado = MagicMock()
        resultado.first.return_value = (11,)
        return resultado

    conn = MagicMock()
    conn.execute.side_effect = execute
    movimiento = d.Movimiento("sint:e1:s01:1", tipo, naturaleza, Decimal("25.00"))
    assert d.registrar_movimiento(conn, movimiento, 4, ("001", 1, "ECU"), 5)
    assert any("INSERT INTO Transacciones.Transaccion" in s for s in sentencias)
    operacion = asiento.call_args.args[1]
    assert (operacion.codigo_plantilla, operacion.id_transaccion) == (evento, 11)


@pytest.mark.parametrize(("ocupadas", "esperada"), [(set(), 2), ({2}, 3), ({2, 3}, 4)])
def test_elige_el_primer_numero_libre(
    monkeypatch: pytest.MonkeyPatch, ocupadas: set[int], esperada: int
) -> None:
    def verificar() -> None:
        if d.ENTIDAD_B in ocupadas:
            raise d.ErrorDatos("ocupada")

    monkeypatch.setattr(d, "ENTIDAD_B", 2)
    monkeypatch.setattr(d, "verificar_entidad_b", verificar)
    assert d.elegir_entidad_b() == esperada == d.ENTIDAD_B
