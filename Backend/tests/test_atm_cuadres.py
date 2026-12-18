"""E10-03: reglas del cuadre y del arqueo del cajero con SQL simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import cuadres as cu
from app.modules.contabilidad.asientos import ErrorContable

AHORA = datetime(2026, 12, 7, 10, 0)


class _Conn:
    @contextmanager
    def begin(self):
        yield


class _Aud:
    id_registro = None

    def confirmar(self, *a, **k):
        pass


@contextmanager
def _auditar(*a, **k):
    yield _Aud()


def _fila(**kw):
    base = {
        "IdCuadreATM": 5,
        "IdATM": 1,
        "FechaContable": date(2026, 12, 7),
        "SaldoInicial": Decimal(100),
        "TotalDepositos": Decimal(50),
        "TotalRetiros": Decimal(30),
        "SaldoFinalTeorico": Decimal(120),
        "SaldoFinalFisico": None,
        "Diferencia": None,
        "ConteoMaquina": None,
        "EstadoCuadre": "PENDIENTE_ARQUEO",
        "Observaciones": None,
        "IdUsuarioResponsable": 1,
        "IdAutorizadoPor": None,
        "FechaHoraCuadre": AHORA,
        "IdAgencia": "001",
        "IdFechaContable": 9,
    }
    return {**base, **kw}


@pytest.fixture
def mundo(monkeypatch):
    m = SimpleNamespace(
        fila=_fila(),
        asientos=[],
        sqls=[],
        falla=False,
        filas_actualizadas=1,
        saldo_gavetas=Decimal("120.00"),
    )
    m.usuario = SimpleNamespace(
        roles=("SUPERVISOR",), agencias_permitidas=lambda: ["001"]
    )
    monkeypatch.setattr(cu, "auditar_atm", _auditar)
    monkeypatch.setattr(cu, "exigir_agencia_autorizada", lambda u, a: a)
    monkeypatch.setattr(cu, "_leer", lambda c, i, bloquear=False: m.fila)
    monkeypatch.setattr(cu.nucleo, "reloj", lambda c: AHORA)

    class _Exec:
        rowcount = 1

        @staticmethod
        def scalar_one_or_none():
            return m.saldo_gavetas

    def ejecutar(stmt, params=None, **k):
        m.sqls.append((str(stmt), params))
        return _Exec()

    conn = SimpleNamespace(execute=ejecutar, begin=_Conn().begin)
    m.conn = conn

    def asiento(c, op):
        if m.falla:
            raise ErrorContable("sin plantilla")
        m.asientos.append((op.codigo_plantilla, op.clave_evento, op.importes))
        return 77

    monkeypatch.setattr(cu, "generar_asiento", asiento)
    monkeypatch.setattr(cu, "_modelo", lambda f: f)
    return m


def _arqueo(fisico, obs=None):
    return cu.CuadreATMArqueo.model_validate(
        {"saldoFinalFisico": Decimal(fisico), "observaciones": obs}
    )


def test_quien_abrio_no_puede_hacer_el_arqueo(mundo):
    with pytest.raises(HTTPException) as e:
        cu.arquear(mundo.conn, mundo.usuario, 1, 5, _arqueo("120"), "")
    assert e.value.detail["code"] == "DOBLE_CUSTODIA_REQUERIDA"
    assert mundo.asientos == []


def test_cuadrado_no_genera_asiento(mundo):
    cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("120"), "")
    assert mundo.asientos == []


def test_faltante_exige_observacion_y_genera_atm_faltante(mundo):
    mundo.saldo_gavetas = Decimal("115.00")
    with pytest.raises(HTTPException) as e:
        cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("115"), "")
    assert e.value.detail["code"] == "OBSERVACION_REQUERIDA"
    cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("115", "billete retenido"), "")
    assert mundo.asientos == [
        ("ATM_FALTANTE", "ATM_CUADRE:5", {"DIFERENCIA": Decimal("5.00")})
    ]


def test_sobrante_genera_atm_sobrante(mundo):
    mundo.saldo_gavetas = Decimal("130.00")
    cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("130", "sobra"), "")
    assert mundo.asientos[0][0] == "ATM_SOBRANTE"
    assert mundo.asientos[0][2] == {"DIFERENCIA": Decimal("10.00")}


def test_arqueo_no_se_repite(mundo):
    mundo.fila = _fila(EstadoCuadre="CUADRADO")
    with pytest.raises(HTTPException) as e:
        cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("120"), "")
    assert e.value.detail["code"] == "CUADRE_NO_PENDIENTE"


def test_sin_plantilla_no_cierra(mundo):
    mundo.falla = True
    mundo.saldo_gavetas = Decimal("115.00")
    with pytest.raises(HTTPException) as e:
        cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("115", "x"), "")
    assert e.value.detail["code"] == "CONTABILIZACION_RECHAZADA"


def test_cuadre_inexistente(mundo):
    mundo.fila = None
    with pytest.raises(HTTPException) as e:
        cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("1"), "")
    assert e.value.status_code == 404


def test_formula_de_totales(monkeypatch):
    valores = iter([Decimal(200), Decimal(20), Decimal(80)])

    class _Esc:
        def __init__(self, v):
            self.v = v

        def scalar_one(self):
            return self.v

    conn = SimpleNamespace(execute=lambda *a, **k: _Esc(next(valores)))
    depositos, retiros = cu.calcular_totales(conn, 1, 9)
    assert depositos == Decimal(200)
    assert retiros == Decimal(100)  # retiros netos 80 + descargas 20


def test_el_asiento_queda_ligado_al_cuadre(mundo):
    mundo.saldo_gavetas = Decimal("115.00")
    cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("115", "retenido"), "")
    enlaces = [p for s, p in mundo.sqls if "SET IdAsientoContable" in s]
    assert enlaces == [{"asiento": 77, "id": 5}]


def test_cuadrado_no_toca_el_enlace(mundo):
    cu.arquear(mundo.conn, mundo.usuario, 2, 5, _arqueo("120"), "")
    assert not [s for s, _ in mundo.sqls if "IdAsientoContable" in s]


def test_cierre_no_lee_el_reloj_antes_de_begin(mundo, monkeypatch):
    """Regresión: reloj() antes de begin() autoinicia la transacción (InvalidRequestError)."""
    from sqlalchemy.exc import InvalidRequestError

    estado = {"tx": False}

    @contextmanager
    def begin():
        if estado["tx"]:
            raise InvalidRequestError("A transaction is already begun")
        estado["tx"] = True
        yield

    def reloj(c):
        estado["tx"] = True  # autobegin, como SQLAlchemy al ejecutar una consulta
        return AHORA

    mundo.conn.begin = begin
    monkeypatch.setattr(cu.nucleo, "reloj", reloj)
    mundo.fila = _fila(EstadoCuadre="EN_REVISION", IdAutorizadoPor=1)
    datos = cu.CuadreATMCierre.model_validate({"resolucion": "Conciliado por prueba"})
    cu.cerrar(mundo.conn, mundo.usuario, 2, 5, datos, "1.1.1.1")
    assert mundo.sqls[-1][1]["ahora"] == AHORA
