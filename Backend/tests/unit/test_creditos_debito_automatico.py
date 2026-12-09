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
    usuario.roles = ("SUPERVISOR",)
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


@pytest.mark.parametrize("autorizado", [True, False])
def test_consentimiento_vincula_cuenta_version_y_auditoria(monkeypatch, autorizado):
    conn = MagicMock()
    primera = Mock()
    primera.one_or_none.return_value = SimpleNamespace(
        IdSolicitud=2, IdCuentaDesembolso=8, Estado="Vigente"
    )
    segunda = Mock()
    segunda.scalar_one_or_none.return_value = 99
    tercero = Mock()
    tercero.one_or_none.return_value = None
    conn.execute.side_effect = (
        [primera] + ([segunda] if autorizado else []) + [tercero, Mock()]
    )
    usuario = Mock()
    usuario.roles = ("SUPERVISOR",)
    usuario.interno.return_value = 17
    monkeypatch.setattr(api, "exigir_agencia_autorizada", lambda *_: "001")
    auditar = Mock()
    monkeypatch.setattr(api, "encolar_evento", auditar)
    version = 1 if autorizado else None
    entrada = api.Consentimiento.model_validate(
        {"autorizado": autorizado, "versionPlan": version}
    )
    assert api.registrar(7, entrada, conn, usuario) is entrada
    assert conn.execute.call_args.args[1]["cuenta"] == 8
    assert conn.execute.call_args.args[1]["version"] == version
    assert auditar.call_args.kwargs["cambios"]["autorizado"] is autorizado


def test_mora_ejecuta_debito_previo_solo_cuando_esta_activo(monkeypatch):
    from app.core.database import db
    from app.core.tareas import ejecutor, registro
    from app.modules.creditos import mora

    engine = MagicMock()
    conexion = engine.connect.return_value.__enter__.return_value
    lectura = conexion.execute.return_value.scalar_one_or_none
    monkeypatch.setattr(db, "get_engine", lambda _: engine)
    acciones = []
    cobro = Mock(side_effect=lambda _: acciones.append("debito") or ejecutor.Conteo())
    aplicar_mora = Mock(
        side_effect=lambda: acciones.append("mora") or ejecutor.Conteo()
    )
    monkeypatch.setattr(ejecutor, "ejecutar", cobro)
    monkeypatch.setattr(mora, "ejecutar", aplicar_mora)
    lectura.return_value = 1
    registro._devengar_mora_credito()
    assert acciones == ["debito", "mora"]
    lectura.return_value = None
    registro._devengar_mora_credito()
    assert acciones == ["debito", "mora", "mora"]
