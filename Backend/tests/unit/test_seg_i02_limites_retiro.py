from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.parametros import limites, limites_retiro
from app.modules.transacciones import nucleo


@pytest.mark.parametrize("cliente", [None, 31])
def test_limite_diario_compartido_por_cuenta_o_socio(cliente):
    datos = limites.LimiteEntrada.model_validate(
        {
            "codigoTipoTransaccion": "Retiro",
            "idCanal": None,
            "idClienteLimite": cliente,
            "montoMaximoDiario": "200.00",
            "vigenciaDesde": "2026-12-28",
        }
    )
    assert datos.id_cliente_limite == cliente
    with pytest.raises(ValidationError):
        limites.LimiteEntrada.model_validate(
            {
                **datos.model_dump(),
                "id_canal": 3,
                "id_cliente_limite": 31,
            }
        )


@pytest.mark.parametrize(
    ("por_cuenta", "por_persona", "maximo_persona", "excede"),
    [
        ("0", "0", None, False),
        ("150", "150", None, True),
        ("50", "50", None, False),
        ("0", "150", Decimal(200), True),
    ],
)
def test_retiro_considera_lo_registrado_antes_de_ejecutar(
    por_cuenta, por_persona, maximo_persona, excede
):
    conn = Mock()
    conn.execute.return_value.one.side_effect = [
        SimpleNamespace(limite_cuenta=Decimal(200), limite_persona=maximo_persona),
        SimpleNamespace(
            acumulado_cuenta=Decimal(por_cuenta), acumulado_persona=Decimal(por_persona)
        ),
    ]
    conn.execute.return_value.scalar_one.return_value = 0
    assert limites_retiro.supera_limite(conn, 2, 31, 7, Decimal(150)) is excede
    sql, params = conn.execute.call_args.args
    assert "t.IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))" in str(sql)
    assert "t.IdCanal" not in str(sql)
    assert params == {"cuenta": 2, "persona": 31, "fecha": 7}
    if maximo_persona is not None:
        (_, parametros_bloqueo), _ = conn.execute.call_args_list[1]
        assert parametros_bloqueo["recurso"] == "Parametros.LimiteRetiro:31:7"


@pytest.mark.parametrize("canal", ["ATM", "VENT"])
def test_excedente_en_el_nucleo_rechaza_cajero_y_pide_aprobacion_en_caja(
    monkeypatch, canal
):
    adaptador = Mock(spec=nucleo.AdaptadorCanal)
    adaptador.codigo_canal = canal
    adaptador.aplica_cupos = True
    adaptador.agencia = None
    adaptador.bloquear_contexto.return_value = None
    adaptador.cuentas_relacionadas.return_value = ()
    adaptador.presentante.return_value = None
    adaptador.requiere_aprobacion_adicional.return_value = False
    adaptador.roles_cupo.return_value = ()
    peticion = nucleo.Peticion(Mock(), 7, "ip", "clave", b"huella")
    peticion.fecha_hora = datetime(2026, 12, 28, 10)
    conn = Mock()
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 7)
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "D"})
    monkeypatch.setattr(nucleo, "grupos_limite", lambda *_: ())
    monkeypatch.setattr(nucleo, "verificar_operable", lambda *_, **__: None)
    monkeypatch.setattr(nucleo.cuentas_repo, "obtener_titular_cuenta", lambda *_: 31)
    monkeypatch.setattr(nucleo.clientes_repo, "bloquear_cliente", lambda *_: None)
    monkeypatch.setattr(
        nucleo.repository, "obtener_cuenta", lambda *_: {"Estado": "Activa"}
    )
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    monkeypatch.setattr(
        nucleo, "autorizar", lambda *_, **__: ({"CodigoRespuesta": "00"}, None)
    )
    comprobar = Mock(return_value=True)
    monkeypatch.setattr(limites_retiro, "supera_limite", comprobar)

    if canal == "ATM":
        with pytest.raises(nucleo.Rechazo) as error:
            nucleo._validar(
                conn,
                adaptador,
                peticion,
                "Retiro",
                2,
                5,
                Decimal(150),
                prevalidacion=False,
            )
        detalle = cast(object, error.value.error.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "CUPO_DIARIO_EXCEDIDO"
    else:
        resultado = nucleo._validar(
            conn, adaptador, peticion, "Retiro", 2, 5, Decimal(150), prevalidacion=False
        )
        assert resultado[2] is True
    comprobar.assert_called_once_with(conn, 5, 31, 7, Decimal(150))
