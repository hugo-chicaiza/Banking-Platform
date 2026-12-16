"""E10-01: reglas del adaptador ATM sobre el núcleo, sin SQL."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import retiros_nucleo as rn
from app.modules.atm.retiros_service import BilletesPreparados
from app.modules.atm.schemas import AtmRetiroRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado
from app.modules.transacciones.dependencias import DatosAsiento


def _sesion(tarjeta=5) -> SesionATM:
    return SesionATM("jti", datetime(2026, 12, 6, 11), 10, tarjeta, (77,))


def _terminal() -> TerminalAutenticado:
    return TerminalAutenticado("cred", "ATM00001", 9, b"x")


def _entrada(monto="40.00", registro="A1B2C3D4E5F6") -> AtmRetiroRequest:
    return AtmRetiroRequest.model_validate(
        {"idCuenta": 77, "monto": Decimal(monto), "registroUnico": registro}
    )


def _gaveta(idg, valor, cantidad, estado="A"):
    return {
        "IdGaveta": idg,
        "IdDenominacion": idg,
        "CantidadActual": cantidad,
        "Capacidad": 1000,
        "Estado": estado,
        "Valor": Decimal(valor),
        "TipoPieza": "Billete",
        "EstadoDenominacion": "A",
    }


def _adaptador(gavetas=None) -> rn.AdaptadorATM:
    a = rn.AdaptadorATM(rn.DependenciasATM(2), _sesion(), _terminal(), _entrada(), 77)
    a.gavetas = gavetas if gavetas is not None else [_gaveta(1, 20, 10)]
    return a


def test_huella_no_depende_de_la_hora_del_dispositivo():
    a = rn.huella(_sesion(), _entrada())
    con_fecha = AtmRetiroRequest.model_validate(
        {
            "idCuenta": 77,
            "monto": Decimal("40.00"),
            "registroUnico": "A1B2C3D4E5F6",
            "fechaHoraDispositivo": "2026-12-06T10:00:00-05:00",
        }
    )
    assert rn.huella(_sesion(), con_fecha) == a


def test_huella_distingue_tarjeta_monto_y_cuenta():
    base = rn.huella(_sesion(), _entrada())
    assert rn.huella(_sesion(tarjeta=6), _entrada()) != base
    assert rn.huella(_sesion(), _entrada("60.00")) != base


def test_usuario_terminal_no_lleva_datos_de_tarjeta():
    u = rn.usuario_terminal(_terminal(), _sesion())
    assert u.id_usuario == "atm:ATM00001" and u.roles == ("ATM",)
    assert "5" not in u.nombre


def test_monto_debe_ser_multiplo_de_la_denominacion_minima():
    a = _adaptador()
    a.entrada = _entrada("30.00")
    with pytest.raises(HTTPException) as e:
        a.validar(None, None, False)
    assert e.value.status_code == 400


def test_sin_gavetas_activas_es_sin_efectivo_y_se_registra_como_rechazo():
    a = _adaptador([_gaveta(1, 20, 10, estado="I")])
    with pytest.raises(HTTPException) as e:
        a.validar(None, None, False)
    assert e.value.detail["code"] == "ATM_SIN_EFECTIVO"
    assert "ATM_SIN_EFECTIVO" in a.codigos_rechazo


def test_custodio_arma_billetes_o_falla_sin_efectivo():
    a = _adaptador([_gaveta(1, 20, 1)])
    with pytest.raises(HTTPException) as e:
        a.verificar_custodio(None, None, Decimal("40.00"), False)
    assert e.value.detail["code"] == "ATM_SIN_EFECTIVO"
    a = _adaptador([_gaveta(1, 20, 5)])
    a.verificar_custodio(None, None, Decimal("40.00"), False)
    assert a.billetes == (BilletesPreparados(1, 1, 2),)


def test_traduce_codigos_del_autorizador():
    a = _adaptador()
    t = a.traducir_autorizacion
    assert (
        t("51", {"Comision": Decimal("0.45")}, Decimal(40), False).detail["code"]
        == "FONDOS_INSUFICIENTES"
    )
    assert (
        t("61", {"CapaLimite": "CUENTA"}, Decimal(40), False).detail["code"]
        == "CUPO_DIARIO_EXCEDIDO"
    )
    assert (
        t(
            "61", {"CapaLimite": "INSTITUCION", "Mensaje": "x"}, Decimal(40), False
        ).detail["code"]
        == "LIMITE_INSTITUCIONAL_EXCEDIDO"
    )
    assert (
        t("65", {}, Decimal(40), False).detail["code"] == "LIMITE_FRECUENCIA_EXCEDIDO"
    )
    assert t("05", {}, Decimal(40), False).status_code == 409
    sin_cupo = t(
        "05", {"Mensaje": "Canal sin cupo vigente del producto."}, Decimal(40), False
    )
    assert (sin_cupo.status_code, sin_cupo.detail["code"]) == (
        422,
        "CUPO_CANAL_NO_CONFIGURADO",
    )


def test_los_cupos_no_usan_grupos_de_personal():
    assert _adaptador().roles_cupo(None) == ()  # type: ignore[arg-type]


def test_efectivo_baja_cada_gaveta_ligada_a_transaccion_y_asiento(monkeypatch):
    llamadas = []
    monkeypatch.setattr(
        rn.repo_gavetas, "descontar_gaveta", lambda *a: llamadas.append(a)
    )
    a = _adaptador()
    a.billetes = (BilletesPreparados(1, 1, 1), BilletesPreparados(2, 2, 3))
    a.registrar_efectivo(
        "conn", SimpleNamespace(id_fecha_contable=9), "Retiro", False, 2001, 88
    )
    assert llamadas == [("conn", 1, 1, 2001, 9), ("conn", 2, 3, 2001, 9)]


def test_sin_billetes_no_se_registra_efectivo():
    with pytest.raises(RuntimeError):
        _adaptador().registrar_efectivo("conn", None, "Retiro", False, 1, 1)


def test_si_falla_la_gaveta_la_excepcion_sube_para_revertir(monkeypatch):
    def falla(*a):
        raise ValueError("La gaveta no admite el movimiento.")

    monkeypatch.setattr(rn.repo_gavetas, "descontar_gaveta", falla)
    a = _adaptador()
    a.billetes = (BilletesPreparados(1, 1, 1),)
    with pytest.raises(ValueError):
        a.registrar_efectivo(
            "conn", SimpleNamespace(id_fecha_contable=9), "Retiro", False, 1, 1
        )


def test_comprobante_agrupa_denominaciones_y_no_expone_pan(monkeypatch):
    monkeypatch.setattr(rn.trx_repo, "comision_de", lambda c, i: Decimal("0.45"))
    monkeypatch.setattr(rn.trx_repo, "saldo_disponible", lambda c, i: Decimal("959.55"))
    fila = {
        "IdTransaccion": 2001,
        "NumeroComprobante": "ATM-1 ",
        "TipoTransaccion": "Retiro",
        "Estado": "Completada",
        "CodigoRespuesta": "00",
        "Monto": Decimal("40.00"),
        "IdCuenta": 77,
        "FechaHoraSistema": datetime(2026, 12, 6, 10, 30),
    }
    c = _adaptador()._resultado(
        "conn", fila, (BilletesPreparados(1, 3, 1), BilletesPreparados(2, 3, 1))
    )
    assert c.numero_comprobante == "ATM-1"
    assert [(d.id_denominacion, d.cantidad) for d in c.denominaciones] == [(3, 2)]
    assert "tarjeta" not in c.model_dump_json().lower()
    assert rn.ComprobanteRetiro.model_validate_json(c.model_dump_json()) == c


def test_asiento_usa_la_plantilla_de_retiro_atm(monkeypatch):
    usadas = []
    monkeypatch.setattr(
        rn, "contabilizar_por_plantilla", lambda c, d, e: usadas.append(e) or 55
    )
    d = DatosAsiento(2001, "Retiro", "Normal", Decimal(40), "001", 1)
    assert rn.DependenciasATM(2).contabilizar("conn", d) == 55
    assert usadas == ["RET_EFECTIVO_ATM"]
    with pytest.raises(HTTPException):  # otro tipo: falla cerrada (501)
        rn.DependenciasATM(2).contabilizar(
            "conn", DatosAsiento(1, "Reverso", "Reverso", Decimal(1), "001", 1)
        )
