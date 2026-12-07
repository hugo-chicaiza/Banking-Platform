"""E10-01: reglas de la transferencia del ATM (mismo propietario) con SQL simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import transferencias_nucleo as tn
from app.modules.atm.schemas import AtmTransferenciaRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado


class _Resultado:
    def __init__(self, fila):
        self.fila = fila

    def mappings(self):
        return self

    def one_or_none(self):
        return self.fila


class _Conn:
    def __init__(self, fila):
        self.fila = fila
        self.consultas = []

    def execute(self, sql, params=None):
        self.consultas.append(params)
        return _Resultado(self.fila)


def _entrada(destino="2201000000028"):
    return AtmTransferenciaRequest.model_validate(
        {
            "idCuentaOrigen": 77,
            "numeroCuentaDestino": destino,
            "monto": Decimal("40.00"),
            "registroUnico": "A1B2C3D4E5F6",
        }
    )


def _sesion():
    return SesionATM("jti", None, 10, 5, (77,))


def test_destino_del_mismo_titular_devuelve_su_id():
    fila = {"IdCuenta": 88, "ClienteDestino": 4, "ClienteOrigen": 4}
    assert tn.destino_del_mismo_titular(_Conn(fila), 77, " 2201000000028 ") == 88


@pytest.mark.parametrize(
    "fila",
    [
        None,  # no existe
        {"IdCuenta": 88, "ClienteDestino": 9, "ClienteOrigen": 4},  # otro propietario
    ],
)
def test_inexistente_y_ajena_dan_el_mismo_404(fila):
    with pytest.raises(HTTPException) as e:
        tn.destino_del_mismo_titular(_Conn(fila), 77, "2201000000028")
    assert e.value.status_code == 404
    assert e.value.detail["code"] == "CUENTA_DESTINO_NO_ENCONTRADA"


def test_origen_igual_destino_es_422():
    fila = {"IdCuenta": 77, "ClienteDestino": 4, "ClienteOrigen": 4}
    with pytest.raises(HTTPException) as e:
        tn.destino_del_mismo_titular(_Conn(fila), 77, "2201000000010")
    assert e.value.status_code == 422
    assert e.value.detail["code"] == "CUENTA_DESTINO_IGUAL_ORIGEN"


def test_huella_ignora_mayusculas_del_destino_y_distingue_monto_y_destino():
    base = tn.huella(_sesion(), _entrada("AH00000002"))
    assert base == tn.huella(_sesion(), _entrada("ah00000002"))
    assert base != tn.huella(_sesion(), _entrada("AH00000003"))
    otro = AtmTransferenciaRequest.model_validate(
        {
            "idCuentaOrigen": 77,
            "numeroCuentaDestino": "AH00000002",
            "monto": Decimal("41.00"),
            "registroUnico": "A1B2C3D4E5F6",
        }
    )
    assert base != tn.huella(_sesion(), otro)


def _adaptador():
    deps = SimpleNamespace(id_canal=2)
    return tn.AdaptadorTransferenciaATM(
        deps, _sesion(), TerminalAutenticado("c", "ATM00001", 9, b"x"), _entrada()
    )


def test_el_origen_es_la_cuenta_de_la_tarjeta_y_no_mueve_efectivo():
    a = _adaptador()
    assert a.id_cuenta == 77
    # No toca gavetas ni conexión.
    a.registrar_efectivo(None, None, "Transferencia_Enviada", False, 1, 1)


def test_validar_exige_debito_y_destino_operable(monkeypatch):
    a = _adaptador()
    with pytest.raises(HTTPException) as e:
        a.validar(None, None, True)
    assert e.value.status_code == 503
    a.destino = 88
    monkeypatch.setattr(tn, "cuenta_operable", lambda c, i, t, canal: (False, ["X"]))
    with pytest.raises(HTTPException) as e:
        a.validar(None, None, False)
    assert e.value.detail["code"] == "CUENTA_DESTINO_NO_ENCONTRADA"
    monkeypatch.setattr(tn, "cuenta_operable", lambda c, i, t, canal: (True, []))
    a.validar(None, None, False)


def test_umbral_de_aprobacion_en_la_recepcion_rechaza_409(monkeypatch):
    a = _adaptador()
    a.destino = 88
    a.agencia = "001"
    monkeypatch.setattr(tn.nucleo, "tipo_configurado", lambda c, t: {"Naturaleza": "C"})
    monkeypatch.setattr(
        tn.repository, "operacion_permitida_en_canal", lambda c, t, canal: True
    )
    monkeypatch.setattr(
        tn.nucleo,
        "autorizar",
        lambda *a, **k: ({"CodigoRespuesta": "00", "RequiereAprobacion": True}, []),
    )
    peticion = SimpleNamespace(
        id_fecha_contable=9, fecha_hora=object(), id_usuario=9, usuario=None
    )
    with pytest.raises(HTTPException) as e:
        a.verificar_custodio(None, peticion, Decimal(40), False)
    assert e.value.status_code == 409
