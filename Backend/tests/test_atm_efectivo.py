"""E10-03: abastecimiento/descarga con doble custodia; SQL y bóveda simulados."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import efectivo_service as ef
from app.modules.contabilidad.asientos import ErrorContable

AHORA = datetime(2026, 12, 6, 10, 0)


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
        "id_solicitud": 5,
        "id_atm": 10,
        "id_boveda": 3,
        "tipo": "Abastecimiento",
        "estado": "Pendiente",
        "monto": Decimal("100.00"),
        "gavetas": [{"numero_gaveta": 1, "cantidad": 10}],
        "observaciones": None,
        "solicitado_por": 1,
        "fecha_solicitud": AHORA,
        "resuelto_por": None,
        "fecha_resolucion": None,
        "motivo_rechazo": None,
        "id_asiento_contable": None,
        "id_agencia": "001",
    }
    return {**base, **kw}


@pytest.fixture
def mundo(monkeypatch):
    m = SimpleNamespace(
        fila=_fila(),
        movs=[],
        resueltas=[],
        asiento_falla=False,
        gavetas=[
            {
                "id_gaveta": 7,
                "numero_gaveta": 1,
                "id_denominacion": 4,
                "capacidad": 100,
                "cantidad_actual": 50,
                "estado": "A",
            }
        ],
        monto_boveda=Decimal("100.00"),
    )
    usuario = SimpleNamespace(roles=["SUPERVISOR"], agencias_permitidas=lambda: ["001"])
    m.usuario = usuario
    monkeypatch.setattr(ef, "auditar_atm", _auditar)
    monkeypatch.setattr(ef, "exigir_agencia_autorizada", lambda u, a: a)
    monkeypatch.setattr(ef.repo, "obtener", lambda c, i, bloquear=False: m.fila)
    monkeypatch.setattr(ef.repo, "resolver", lambda *a: m.resueltas.append(a[2]))
    monkeypatch.setattr(
        ef.terminales,
        "obtener",
        lambda c, i, bloquear=False: {"id_agencia": "001", "estado": "A"},
    )
    monkeypatch.setattr(
        ef.terminales, "gavetas", lambda c, i, bloquear=False: m.gavetas
    )
    monkeypatch.setattr(ef.nucleo, "reloj", lambda c: AHORA)
    monkeypatch.setattr(ef.nucleo, "fijar_fecha_contable", lambda c, a: 9)
    monkeypatch.setattr(
        ef.boveda,
        "movimiento_efectivo_atm",
        lambda *a, **k: (50, m.monto_boveda),
    )
    monkeypatch.setattr(ef.boveda, "vincular_asiento_movimiento", lambda *a: None)
    m.enlaces = []
    monkeypatch.setattr(
        ef.repo,
        "vincular_asiento_gavetas",
        lambda c, mov, a: m.enlaces.append((mov, a)),
    )

    def asiento(conn, op):
        if m.asiento_falla:
            raise ErrorContable("sin plantilla")
        m.plantilla = op.codigo_plantilla
        return 88

    monkeypatch.setattr(ef, "generar_asiento", asiento)
    monkeypatch.setattr(
        ef.gavetas_repo,
        "mover_gaveta",
        lambda c, g, d, t, f, **k: m.movs.append(
            (
                g,
                d,
                t,
                f,
                k["id_movimiento_boveda"],
                k["registrado_por"],
                k["autorizado_por"],
                k["es_remanente"],
            )
        ),
    )
    monkeypatch.setattr(ef.terminales, "denominacion", lambda c, i: {"valor": 10})
    monkeypatch.setattr(ef, "_modelo", lambda f: f)
    return m


def test_el_solicitante_no_puede_confirmar(mundo):
    with pytest.raises(HTTPException) as e:
        ef.confirmar(_Conn(), mundo.usuario, 1, 5, "")
    assert e.value.detail["code"] == "DOBLE_CUSTODIA_REQUERIDA"
    assert mundo.movs == [] and mundo.resueltas == []


def test_confirma_abastecimiento_con_otra_persona(mundo):
    ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert mundo.plantilla == "DOT_ATM"
    assert mundo.movs == [(7, 10, "ABASTECIMIENTO", 9, 50, 1, 2, None)]
    assert mundo.resueltas == ["Confirmada"]


def test_descarga_resta_y_usa_dev_atm(mundo):
    mundo.fila = _fila(tipo="Descarga")
    ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert mundo.plantilla == "DEV_ATM" and mundo.movs[0][1] == -10
    assert mundo.movs[0][2] == "DESCARGA" and mundo.movs[0][7] is False


def test_solicitud_resuelta_no_se_repite(mundo):
    mundo.fila = _fila(estado="Confirmada")
    with pytest.raises(HTTPException) as e:
        ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert e.value.detail["code"] == "SOLICITUD_YA_RESUELTA"


def test_sin_plantilla_no_marca_resuelta(mundo):
    mundo.asiento_falla = True
    with pytest.raises(HTTPException) as e:
        ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert e.value.detail["code"] == "CONTABILIZACION_RECHAZADA"
    assert mundo.movs == [] and mundo.resueltas == []


def test_monto_distinto_aborta(mundo):
    mundo.monto_boveda = Decimal("90.00")
    with pytest.raises(HTTPException) as e:
        ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert e.value.detail["code"] == "MONTO_CAMBIO"


def test_capacidad_y_piezas(mundo):
    mundo.gavetas[0]["cantidad_actual"] = 95
    with pytest.raises(HTTPException) as e:
        ef._piezas_por_denominacion(
            _Conn(), 10, mundo.fila["gavetas"], "Abastecimiento"
        )
    assert e.value.detail["code"] == "GAVETA_SIN_CAPACIDAD"
    mundo.gavetas[0]["cantidad_actual"] = 5
    with pytest.raises(HTTPException) as e:
        ef._piezas_por_denominacion(_Conn(), 10, mundo.fila["gavetas"], "Descarga")
    assert e.value.detail["code"] == "GAVETA_SIN_PIEZAS"


def test_gaveta_inactiva(mundo):
    mundo.gavetas[0]["estado"] = "I"
    with pytest.raises(HTTPException) as e:
        ef._piezas_por_denominacion(
            _Conn(), 10, mundo.fila["gavetas"], "Abastecimiento"
        )
    assert e.value.detail["code"] == "GAVETA_NO_DISPONIBLE"


def test_modelo_acepta_el_detalle_guardado_en_la_base():
    from app.modules.atm.efectivo_service import _modelo

    modelo = _modelo(_fila())
    assert modelo.gavetas[0].numero_gaveta == 1
    assert modelo.gavetas[0].cantidad == 10


def test_el_asiento_se_liga_a_los_movimientos_de_gaveta(mundo):
    ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert mundo.enlaces == [(50, 88)]


def test_terminal_retirado_no_confirma_efectivo(mundo, monkeypatch):
    monkeypatch.setattr(
        ef.terminales,
        "obtener",
        lambda c, i, bloquear=False: {"id_agencia": "001", "estado": "R"},
    )
    with pytest.raises(HTTPException) as e:
        ef.confirmar(_Conn(), mundo.usuario, 2, 5, "")
    assert e.value.status_code == 409 and e.value.detail["code"] == "TERMINAL_RETIRADO"
    assert mundo.movs == [] and mundo.resueltas == []


def test_descarga_no_excede_lo_no_comprometido(mundo):
    mundo.gavetas[0]["cantidad_actual"] = 50
    detalle = [{"numero_gaveta": 1, "cantidad": 20}]
    ef._piezas_por_denominacion(_Conn(), 10, detalle, "Descarga", {1: 30})
    with pytest.raises(HTTPException) as e:
        ef._piezas_por_denominacion(
            _Conn(), 10, [{"numero_gaveta": 1, "cantidad": 21}], "Descarga", {1: 30}
        )
    assert e.value.status_code == 422 and e.value.detail["code"] == "GAVETA_SIN_PIEZAS"


def test_crear_descarga_consulta_lo_comprometido(mundo, monkeypatch):
    monkeypatch.setattr(ef.repo, "piezas_por_descargar", lambda c, a: {1: 45})
    monkeypatch.setattr(ef.nucleo, "reloj", lambda c: AHORA)
    datos = SimpleNamespace(
        gavetas=[
            SimpleNamespace(model_dump=lambda: {"numero_gaveta": 1, "cantidad": 6})
        ],
        id_boveda=3,
        observaciones=None,
    )
    with pytest.raises(HTTPException) as e:
        ef.crear(_Conn(), mundo.usuario, 1, 10, "Descarga", datos, "")
    assert e.value.detail["code"] == "GAVETA_SIN_PIEZAS"


def test_listar_agrega_nombres_sin_datos_sensibles(mundo, monkeypatch):
    mundo.fila = _fila(resuelto_por=2, estado="Confirmada")
    monkeypatch.setattr(ef.repo, "listar", lambda c, ag, a, e: [mundo.fila])
    monkeypatch.setattr(ef, "_nombres", lambda s, ids: {1: "Ana Pérez", 2: "Luis Mora"})
    monkeypatch.setattr(ef, "_modelo", lambda f: f)
    [s] = ef.listar(_Conn(), _Conn(), mundo.usuario, None, None)
    assert s["solicitado_por_nombre"] == "Ana Pérez"
    assert s["resuelto_por_nombre"] == "Luis Mora"
