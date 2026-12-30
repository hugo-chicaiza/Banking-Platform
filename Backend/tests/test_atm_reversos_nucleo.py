"""E10-01: reglas del reverso del ATM, con el repositorio y el motor contable simulados."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import reversos_nucleo as rv
from app.modules.atm.schemas import AtmReversoRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado

AHORA = datetime(2026, 12, 6, 10, 30)


def _sesion() -> SesionATM:
    return SesionATM("jti", AHORA + timedelta(minutes=5), 10, 5, (77,))


def _original(**kw):
    base = {
        "IdTransaccion": 2001,
        "IdTerminal": 10,
        "IdTarjeta": 5,
        "IdCuenta": 77,
        "TipoOperacion": "Normal",
        "TipoTransaccion": "Retiro",
        "Estado": "Completada",
        "FechaHoraSistema": AHORA - timedelta(minutes=2),
        "Monto": Decimal("40.00"),
        "IdCuentaDestino": None,
        "IdCanal": 2,
        "IdAgencia": "001",
        "NumeroComprobante": "ATM-1",
        "CodigoRespuesta": "00",
    }
    return {**base, **kw}


class _Conn:
    @contextmanager
    def begin(self):
        yield


class _Aud:
    id_registro = None

    def confirmar(self, conn, **kw):
        self.cambios = kw.get("cambios")


@contextmanager
def _auditar(*a, **k):
    yield _Aud()


@pytest.fixture
def mundo(monkeypatch):
    m = SimpleNamespace(
        original=_original(),
        previo=None,
        cobros=[],
        espejos=[],
        gavetas=[],
        atm={"id_atm": 10, "estado": "A"},
    )
    monkeypatch.setattr(rv, "auditar_atm", _auditar)
    monkeypatch.setattr(rv, "revalidar_terminal", lambda t: None)
    monkeypatch.setattr(rv.nucleo, "reloj", lambda c: AHORA)
    monkeypatch.setattr(rv.nucleo, "fijar_fecha_contable", lambda c, a: 99)
    monkeypatch.setattr(rv, "verificar_funcion", lambda *a: None)
    monkeypatch.setattr(rv.saldo_repository, "bloquear_contexto", lambda *a: None)
    monkeypatch.setattr(rv.repository, "obtener_atm_por_id", lambda c, i: m.atm)
    monkeypatch.setattr(rv, "bloquear_numeracion", lambda c: True)
    monkeypatch.setattr(rv.repo, "leer_original", lambda c, i: m.original)
    monkeypatch.setattr(rv.repo, "reverso_de", lambda c, i: m.previo)
    monkeypatch.setattr(
        rv.repo, "cobros_de", lambda c, i: m.cobros if i == 2001 else []
    )
    monkeypatch.setattr(
        rv.trx,
        "obtener_transaccion",
        lambda c, i, bloquear=False: (
            _original(
                IdTransaccion=i,
                Monto=Decimal("0.45"),
                TipoTransaccion="Cobro_Comision",
                IdTerminal=None,
                IdTarjeta=None,
            )
            if i != 2001
            else m.original
        ),
    )

    def espejo(conn, original, **kw):
        m.espejos.append((original["IdTransaccion"], kw["motivo"]))
        return 3000 + len(m.espejos), 8000 + len(m.espejos)

    monkeypatch.setattr(rv, "_espejo", espejo)
    monkeypatch.setattr(
        rv,
        "_comprobante",
        lambda c, i, comision: SimpleNamespace(id=i, comision=comision),
    )
    return m


def _pedir(motivo="TIMEOUT", sesion=None):
    return rv.reversar_retiro(
        _Conn(),
        sesion or _sesion(),
        TerminalAutenticado("c", "ATM00001", 9, b"x"),
        AtmReversoRequest.model_validate({"idTransaccion": 2001, "motivo": motivo}),
        "",
    )


def test_reverso_registra_el_espejo_y_no_toca_las_gavetas(mundo):
    _comprobante, repeticion = _pedir("TIMEOUT")
    assert repeticion is False
    assert mundo.espejos == [(2001, "Reverso ATM TIMEOUT")]
    assert mundo.gavetas == []


def test_otros_motivos_tampoco_tocan_las_gavetas(mundo):
    _pedir("CLIENTE_NO_RETIRO_EFECTIVO")
    assert mundo.gavetas == [] and len(mundo.espejos) == 1


def test_la_comision_se_devuelve_con_su_propio_espejo(mundo):
    mundo.cobros = [2010]
    comprobante, _ = _pedir("FALLA_DISPENSADOR")
    assert [e[0] for e in mundo.espejos] == [2010, 2001]
    assert comprobante.comision == Decimal("0.45")


def test_repetir_el_reverso_devuelve_el_mismo_sin_escribir(mundo):
    mundo.previo = {"IdTransaccion": 3001}
    _, repeticion = _pedir()
    assert repeticion is True
    assert mundo.espejos == [] and mundo.gavetas == []


@pytest.mark.parametrize(
    "cambio",
    [{"IdTerminal": 11}, {"IdTarjeta": 6}, {"IdCuenta": 78}],
)
def test_original_ajeno_es_404_sin_revelar_nada(mundo, cambio):
    mundo.original = _original(**cambio)
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.status_code == 404
    mundo.previo = {"IdTransaccion": 3001}  # tampoco repite el reverso de otro
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.status_code == 404


def test_inexistente_es_404(mundo):
    mundo.original = None
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.status_code == 404


@pytest.mark.parametrize(
    "cambio",
    [
        {"Estado": "Reversada"},
        {"Estado": "Rechazada"},
        {"TipoOperacion": "Reverso"},
        {"TipoTransaccion": "Consulta"},
    ],
)
def test_no_reversable(mundo, cambio):
    mundo.original = _original(**cambio)
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert (
        e.value.status_code == 409
        and e.value.detail["code"] == "TRANSACCION_NO_REVERSABLE"
    )
    assert mundo.espejos == []


def test_fuera_de_plazo(mundo):
    mundo.original = _original(
        FechaHoraSistema=AHORA - timedelta(minutes=rv.VENTANA_MINUTOS + 1)
    )
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.detail["code"] == "REVERSO_FUERA_DE_PLAZO"


def test_terminal_retirado_no_opera_pero_fuera_de_servicio_si_puede_reversar(mundo):
    mundo.atm = {"id_atm": 10, "estado": "I"}
    _pedir()
    mundo.atm = None
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.status_code == 403


# --- reverso del par de la transferencia ATM -----------------------------------------


@pytest.fixture
def transferencia(mundo, monkeypatch):
    mundo.original = _original(
        TipoTransaccion="Transferencia_Enviada", IdCuentaDestino=88
    )
    mundo.recibida = _original(
        IdTransaccion=2002,
        TipoTransaccion="Transferencia_Recibida",
        IdCuenta=88,
        IdCuentaDestino=None,
    )
    mundo.detalles = []
    monkeypatch.setattr(rv.repo, "recibida_de", lambda c, i: mundo.recibida)
    monkeypatch.setattr(rv.trx, "saldo_disponible", lambda c, i: Decimal(500))

    def espejo(conn, original, **kw):
        mundo.espejos.append((original["IdTransaccion"], kw["motivo"]))
        mundo.detalles.append(kw.get("con_asiento", True))
        return 3000 + len(mundo.espejos), 8000 + len(mundo.espejos)

    monkeypatch.setattr(rv, "_espejo", espejo)
    return mundo


def test_reversa_el_par_como_una_unidad_y_solo_la_enviada_lleva_asiento(transferencia):
    _, repeticion = _pedir("TIMEOUT")
    assert repeticion is False
    assert [e[0] for e in transferencia.espejos] == [2002, 2001]
    assert transferencia.detalles == [False, True]


def test_comision_de_cada_pata_se_reversa_y_solo_la_del_origen_se_informa(
    transferencia, monkeypatch
):
    monkeypatch.setattr(
        rv.repo,
        "cobros_de",
        lambda c, i: {2001: [2010], 2002: [2020]}.get(i, []),
    )
    comprobante, _ = _pedir()
    assert [e[0] for e in transferencia.espejos] == [2010, 2020, 2002, 2001]
    assert comprobante.comision == Decimal("0.45")


def test_destino_sin_saldo_para_devolver_no_reversa_nada(transferencia, monkeypatch):
    monkeypatch.setattr(rv.trx, "saldo_disponible", lambda c, i: Decimal(10))
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.detail["code"] == "REVERSO_SALDO_DESTINO_INSUFICIENTE"
    assert transferencia.espejos == []


@pytest.mark.parametrize(
    "cambio", [{"Estado": "Reversada"}, {"IdCuenta": 99}, {"Monto": Decimal(1)}]
)
def test_recibida_inconsistente_no_se_reversa(transferencia, cambio):
    transferencia.recibida = {**transferencia.recibida, **cambio}
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.detail["code"] == "TRANSACCION_NO_REVERSABLE"
    assert transferencia.espejos == []


def test_transferencia_de_una_sola_transaccion_se_reversa_sola(
    transferencia, monkeypatch
):
    monkeypatch.setattr(rv.repo, "recibida_de", lambda c, i: None)
    _pedir()
    assert [e[0] for e in transferencia.espejos] == [2001]


def test_no_se_puede_reversar_la_recibida_directamente(mundo):
    mundo.original = _original(TipoTransaccion="Transferencia_Recibida")
    with pytest.raises(HTTPException) as e:
        _pedir()
    assert e.value.detail["code"] == "TRANSACCION_NO_REVERSABLE"


@pytest.mark.parametrize(
    ("marcada", "estado", "falla"),
    [
        (True, None, False),
        (False, "Reversada", False),
        (False, "Completada", True),
    ],
)
def test_confirmar_reversada_acepta_la_marca_del_trigger(
    monkeypatch, marcada, estado, falla
):
    monkeypatch.setattr(rv.trx, "marcar_reversada", lambda c, i: marcada)
    monkeypatch.setattr(
        rv.trx, "obtener_transaccion", lambda c, i, bloquear=False: {"Estado": estado}
    )
    if falla:
        with pytest.raises(HTTPException) as e:
            rv._confirmar_reversada(None, 1)
        assert e.value.detail["code"] == "TRANSACCION_YA_REVERSADA"
    else:
        rv._confirmar_reversada(None, 1)
