"""E10-01: reglas de la transferencia del ATM (mismo propietario) con SQL simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import transferencias_nucleo as tn
from app.modules.atm.schemas import AtmTransferenciaRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado
from app.modules.transacciones.dependencias import DatosAsiento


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


# --- dos transacciones: enviada + recibida en un solo commit -------------------------


class _Fila:
    def scalar_one(self):
        return 1


class _ConnPar:
    def execute(self, sql, params=None):
        return _Fila()

    def scalars(self, sql, params=None):
        return []


@pytest.fixture
def par(monkeypatch):
    m = SimpleNamespace(
        insertadas=[], movimientos=[], claves=[], cobros=[], asientos=[], falla=None
    )
    a = _adaptador()
    a.destino = 88
    a.agencia = "001"
    a.fecha_hora = object()  # type: ignore[attr-defined]
    a.atm_deps = SimpleNamespace(  # type: ignore[attr-defined]
        id_canal=2, config=SimpleNamespace(prefijo="ATM", procesamiento="400000")
    )
    a.peticion = SimpleNamespace(  # type: ignore[attr-defined]
        clave="A1B2C3D4E5F6", ip="10.0.0.1", id_usuario=9, id_fecha_contable=9
    )
    m.adaptador = a
    monkeypatch.setattr(tn, "obtener_por_id", lambda c, i: {"fecha": "2026-12-16"})
    monkeypatch.setattr(tn, "cuenta_contable", lambda *x: 5)
    monkeypatch.setattr(
        tn,
        "numerar_transaccion",
        lambda *x: SimpleNamespace(
            numero_comprobante="ATM-2",
            secuencial="000002",
            numero_autorizacion="2",
            codigo_procesamiento="400000",
            stan="000002",
            rrn="2",
        ),
    )
    monkeypatch.setattr(tn.repository, "buscar_por_registro_unico", lambda c, r: None)

    def insertar(conn, datos):
        if m.falla == "recibida":
            raise RuntimeError("falla de la segunda pata")
        m.insertadas.append(datos)
        return 3002

    monkeypatch.setattr(tn.repository, "insertar_transaccion", insertar)
    monkeypatch.setattr(
        tn.repository, "vincular_clave", lambda c, i, k: m.claves.append((i, k))
    )

    def mover(conn, id_trx, cuenta, tipo, rol, monto, fecha):
        if m.falla == "movimiento":
            raise RuntimeError("falla del movimiento")
        m.movimientos.append((id_trx, cuenta, tipo, monto))

    monkeypatch.setattr(tn.repository, "aplicar_movimiento_cuenta", mover)
    monkeypatch.setattr(
        tn.cobro_ventanilla,
        "registrar",
        lambda c, i, cobros, destino=False: m.cobros.append((i, destino)),
    )

    def asiento(conn, operacion):
        m.asientos.append(operacion.id_transaccion)
        return 700

    monkeypatch.setattr(tn, "generar_asiento", asiento)
    return m


def _datos():
    return DatosAsiento(3001, "Transferencia_Enviada", "Normal", Decimal(40), "001", 9)


def test_registra_la_recibida_enlazada_con_clave_derivada_y_su_credito(par):
    assert par.adaptador.contabilizar(_ConnPar(), _datos()) == 700
    (recibida,) = par.insertadas
    assert recibida["tipo_transaccion"] == "Transferencia_Recibida"
    assert recibida["id_cuenta"] == 88 and recibida["id_cuenta_destino"] is None
    assert recibida["id_relacionada"] == 3001 and recibida["monto"] == Decimal(40)
    assert recibida["id_canal"] == 2 and recibida["estado"] == "Completada"
    # Clave derivada: el cliente solo puede enviar 12 alfanuméricos, no colisiona.
    assert par.claves == [(3002, "A1B2C3D4E5F6-R")]
    # El crédito va en la recibida; el débito del origen lo aplica el núcleo en la enviada.
    assert par.movimientos == [(3002, 88, "C", Decimal(40))]
    assert par.cobros == [(3002, True)]
    # Un solo asiento, atado a la enviada.
    assert par.asientos == [3001]
    assert par.adaptador.peticion.cambios_auditoria == {
        "idTransaccionEnviada": 3001,
        "idTransaccionRecibida": 3002,
    }


@pytest.mark.parametrize("falla", ["recibida", "movimiento"])
def test_si_falla_la_segunda_pata_sube_el_error_sin_asiento(par, falla):
    par.falla = falla
    with pytest.raises(RuntimeError):
        par.adaptador.contabilizar(_ConnPar(), _datos())
    # El núcleo ejecuta todo dentro de `conn.begin()`: la excepción revierte ambas patas.
    assert par.asientos == []


def test_comision_de_recepcion_igual_a_la_del_origen_es_ambigua(par):
    class _Con(_ConnPar):
        def scalars(self, sql, params=None):
            return [7]

    par.adaptador.cobros_recepcion = [SimpleNamespace(id_comision=7)]
    with pytest.raises(HTTPException) as e:
        par.adaptador.contabilizar(_Con(), _datos())
    assert e.value.detail["code"] == "COMISION_TRANSFERENCIA_AMBIGUA"
    assert par.asientos == []


def test_el_comprobante_es_uno_solo_y_sin_pan(monkeypatch):
    monkeypatch.setattr(tn.base.trx_repo, "comision_de", lambda c, i: Decimal(0))
    monkeypatch.setattr(
        tn.base.trx_repo, "saldo_disponible", lambda c, i: Decimal("960.00")
    )
    fila = {
        "IdTransaccion": 3001,
        "NumeroComprobante": "ATM-1 ",
        "TipoTransaccion": "Transferencia_Enviada",
        "Estado": "Completada",
        "CodigoRespuesta": "00",
        "Monto": Decimal("40.00"),
        "IdCuenta": 77,
        "FechaHoraSistema": datetime(2026, 12, 16, 10, 0),
    }
    comprobante = _adaptador()._resultado("conn", fila, ())
    texto = comprobante.model_dump_json().lower()
    assert comprobante.id_transaccion == 3001 and comprobante.comision == 0
    assert "recibida" not in texto and "tarjeta" not in texto
    assert "2201000000028" not in texto


def test_el_destino_no_activo_responde_404_uniforme(monkeypatch):
    a = _adaptador()
    a.destino = 88
    monkeypatch.setattr(tn, "cuenta_operable", lambda c, i, t, canal: (False, ["I"]))
    with pytest.raises(HTTPException) as e:
        a.validar(None, None, False)
    assert e.value.status_code == 404
