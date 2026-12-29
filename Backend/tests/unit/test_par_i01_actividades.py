"""PAR-006: la matriz de actividades por tipo de oficina y su aplicación en el núcleo."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos.desembolso_sis import AdaptadorDesembolso
from app.modules.organizacion import actividades
from app.modules.transacciones import nucleo, sistema


def _fila(transaccion: str, permitida: bool, producto: int | None = None) -> dict:
    return {
        "Codigo": "AGENCIA-NORTE",
        "TipoAgencia": "Ventanilla",
        "CodigoTransaccion": transaccion,
        "IdProducto": producto,
        "Permitida": permitida,
    }


def _verificar(
    monkeypatch: pytest.MonkeyPatch,
    filas: list[dict[str, Any]],
    producto: int | None = 7,
) -> None:
    monkeypatch.setattr(actividades, "_reglas", lambda *_: filas)
    monkeypatch.setattr(actividades, "_producto", lambda *_: producto)
    actividades.verificar(MagicMock(), "005", "Desembolso_Credito", lambda: 1)


@pytest.mark.parametrize(
    "filas",
    [
        [],  # tipo sin configurar: la instalación no se bloquea
        [_fila("Desembolso_Credito", True)],
        [_fila("Desembolso_Credito", False), _fila("Desembolso_Credito", True, 7)],
    ],
)
def test_admite(monkeypatch: pytest.MonkeyPatch, filas: list[dict]) -> None:
    _verificar(monkeypatch, filas)


@pytest.mark.parametrize(
    "filas",
    [
        [_fila("Deposito", True)],  # configurado y sin permiso para desembolsar
        [_fila("Desembolso_Credito", False)],
        [_fila("Desembolso_Credito", True), _fila("Desembolso_Credito", False, 7)],
        [_fila("Desembolso_Credito", True, 8)],  # permiso de otro producto
    ],
)
def test_rechaza_con_motivo(monkeypatch: pytest.MonkeyPatch, filas: list[dict]) -> None:
    with pytest.raises(HTTPException) as error:
        _verificar(monkeypatch, filas)
    assert error.value.status_code == 409
    detalle: Any = error.value.detail
    assert detalle["code"] == "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA"
    assert "AGENCIA-NORTE (Ventanilla)" in str(detalle)


def test_alcance_por_adaptador() -> None:
    """Los procesos automáticos quedan fuera; el desembolso no guarda el rechazo."""
    assert nucleo.AdaptadorCanal.aplica_matriz
    assert not sistema.AdaptadorSistema.aplica_matriz
    assert AdaptadorDesembolso.aplica_matriz
    assert not AdaptadorDesembolso.persiste_rechazo_matriz


def test_desembolso_rechazado_no_quema_la_clave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Desembolso sin permiso: rechazo con motivo sin Rechazo persistido; al habilitar
    la oficina, la misma solicitud pasa la validación."""
    deps = Mock()
    deps.orden.subproducto_credito = 4
    adaptador = AdaptadorDesembolso(deps)
    adaptador.agencia = "005"
    for nombre in ("bloquear_contexto", "validar", "verificar_custodio"):
        monkeypatch.setattr(adaptador, nombre, lambda *_, **__: None)
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 20261228)
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "C"})
    monkeypatch.setattr(nucleo.cuentas_repo, "obtener_titular_cuenta", lambda *_: 9)
    monkeypatch.setattr(nucleo.clientes_repo, "bloquear_cliente", lambda *_: None)
    monkeypatch.setattr(
        nucleo.repository,
        "obtener_cuenta",
        lambda _, id_: {"IdCuenta": id_, "Estado": "Activa"},
    )
    monkeypatch.setattr(nucleo.repository, "canal_fuera_de_horario", lambda *_: False)
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    monkeypatch.setattr(nucleo, "verificar_operable", lambda *_: None)
    autorizar = Mock(return_value=({"CodigoRespuesta": "00"}, None))
    monkeypatch.setattr(nucleo, "autorizar", autorizar)
    filas = [_fila("Desembolso_Credito", False, 7)]
    monkeypatch.setattr(actividades, "_reglas", lambda *_: filas)
    productos = Mock(return_value=7)
    monkeypatch.setattr(actividades, "_producto", productos)
    peticion = nucleo.Peticion(
        usuario=Mock(roles=("SUPERVISOR",)),
        id_usuario=1,
        ip="",
        clave="CRE-DESEMBOLSO:1",
        huella=b"",
        fecha_hora=datetime(2026, 12, 28, 10),
    )

    def validar() -> None:
        nucleo._validar(
            MagicMock(),
            adaptador,
            peticion,
            "Desembolso_Credito",
            1,
            10,
            Decimal(100),
            prevalidacion=False,
        )

    with pytest.raises(HTTPException) as error:
        validar()
    detalle: Any = error.value.detail
    assert detalle["code"] == "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA"
    assert productos.call_args.args[1] == 4  # el producto del crédito, no el de ahorro
    autorizar.assert_not_called()

    filas[0]["Permitida"] = True
    validar()
    autorizar.assert_called_once()
