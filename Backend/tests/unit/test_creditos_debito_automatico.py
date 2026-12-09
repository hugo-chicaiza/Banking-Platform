from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.creditos import debito_automatico as debito
from app.modules.creditos import debito_automatico_api as api
from app.modules.creditos.pagos import CuotaPendiente

HOY = date(2026, 12, 9)


@pytest.mark.parametrize("disponible", [Decimal(29), Decimal(30)])
def test_debito_intenta_la_cuota_completa_y_audita(
    monkeypatch: pytest.MonkeyPatch, disponible: Decimal
) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = disponible
    conn.execute.return_value.scalar_one_or_none.return_value = Decimal(30)
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Cuenta=4, Agencia="001"
    )
    titularidad = Mock()
    monkeypatch.setattr(debito.pagos, "_datos_credito", titularidad)
    cuota = CuotaPendiente(8, 1, HOY, Decimal(20), Decimal(10), Decimal(0), Decimal(0))
    monkeypatch.setattr(debito.pagos, "_cuotas_exigibles", Mock(return_value=(cuota,)))
    pago = Mock(return_value=(SimpleNamespace(id_transaccion=11), False))
    monkeypatch.setattr(debito.pagos, "ejecutar_pago", pago)
    evento = Mock()
    monkeypatch.setattr(debito, "encolar_evento", evento)

    pagada = debito.intentar(conn, credito=7, fecha=HOY, canal=2, actor=17)

    titularidad.assert_called_once_with(conn, 7, agencia="001", cuenta=4)
    if disponible < cuota.total:
        assert pagada is False
        pago.assert_not_called()
        assert evento.call_args.kwargs["codigo"] == debito.SIN_FONDOS
        assert conn.execute.call_args.args[1]["transaccion"] is None
    else:
        assert pagada is True
        assert pago.call_args.kwargs["monto"] == cuota.total
        assert pago.call_args.kwargs["debito_automatico"] is True
        assert pago.call_args.kwargs["clave"] == "E916-20261209"
        assert evento.call_args.kwargs["codigo"] == debito.CODIGO
        assert conn.execute.call_args.args[1]["transaccion"] == 11


def test_debito_no_repite_intento_ni_debita_sin_autorizacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = None
    ejecutar = Mock()
    monkeypatch.setattr(debito.pagos, "ejecutar_pago", ejecutar)
    assert not debito.intentar(conn, credito=7, fecha=HOY, canal=2, actor=17)
    ejecutar.assert_not_called()
    consulta = str(conn.execute.call_args.args[0])
    assert "c.DebitoAutomatico=1" in consulta
    assert "i.FechaContable=:fecha" in consulta


@pytest.mark.parametrize(
    "autorizado,version", [(True, None), (False, 1), (True, 32768)]
)
def test_consentimiento_exige_version_exacta_solo_al_autorizar(
    autorizado: bool,
    version: int | None,
) -> None:
    with pytest.raises(ValidationError):
        api.Consentimiento.model_validate(
            {"autorizado": autorizado, "versionPlan": version}
        )


def test_consentimiento_bloquea_el_registro_por_quien_cargo_el_contrato(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    credito = SimpleNamespace(IdSolicitud=1, IdCuentaDesembolso=8, Estado="Vigente")
    datos_credito = Mock()
    datos_credito.one_or_none.return_value = credito
    datos_firma = Mock()
    datos_firma.scalar_one_or_none.return_value = 17
    conn.execute.side_effect = [datos_credito, datos_firma]
    usuario = Mock()
    usuario.interno.return_value = 17
    monkeypatch.setattr(api, "exigir_agencia_autorizada", lambda *_: "001")
    with pytest.raises(HTTPException, match="VALIDACION_PROPIA_DENEGADA"):
        api.registrar(
            7,
            api.Consentimiento.model_validate({"autorizado": True, "versionPlan": 1}),
            conn,
            usuario,
        )
    assert conn.execute.call_count == 2
