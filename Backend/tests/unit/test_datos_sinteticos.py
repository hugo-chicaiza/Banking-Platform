"""Generador de datos sintéticos (AIS-I08.1), sin SQL Server."""

from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, event, select, text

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
    monkeypatch.setattr(d, "verificar_politicas", escritura)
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


@pytest.mark.parametrize(
    ("propias", "ajenas", "valida"), [(1, 0, True), (1, 2, False), (0, 0, False)]
)
def test_exige_politicas_activas(
    monkeypatch: pytest.MonkeyPatch, propias: int, ajenas: int, valida: bool
) -> None:
    cuentas = iter([propias, ajenas])
    conn = SimpleNamespace(
        execute=lambda _: SimpleNamespace(scalar_one=lambda: next(cuentas))
    )
    motor = SimpleNamespace(connect=lambda: nullcontext(conn))
    monkeypatch.setattr(d, "get_engine", lambda _: motor)
    if valida:
        d.verificar_politicas()
    else:
        with pytest.raises(ErrorDatos):
            d.verificar_politicas()


def test_sin_politicas_no_se_escribe(monkeypatch: pytest.MonkeyPatch) -> None:
    def negar() -> None:
        raise ErrorDatos("no")

    monkeypatch.setattr(d, "verificar_destino", lambda _: None)
    monkeypatch.setattr(d, "verificar_politicas", negar)
    for nombre in ("registrar_entidad_b", "sembrar", "poblar"):
        monkeypatch.setattr(d, nombre, lambda *_, **__: pytest.fail("escribe"))
    with pytest.raises(ErrorDatos):
        d.generar(CONFIRMADO)
