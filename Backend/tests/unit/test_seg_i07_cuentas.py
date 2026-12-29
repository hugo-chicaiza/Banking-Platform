from pydantic import TypeAdapter

from app.core.security.cuentas import NumeroProtegido, enmascarar_cuenta


def test_numero_solo_se_serializa_protegido():
    campo = TypeAdapter(NumeroProtegido)
    assert campo.dump_json("0012345678") == b'"******5678"'
    assert campo.dump_python("0012345678") == "0012345678"
    assert enmascarar_cuenta("1234") == "****"


def test_revelacion_individual_con_permiso_y_mfa(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import pytest
    from fastapi import HTTPException, Request, Response

    from app.core.security.auth import Usuario
    from app.modules.cuentas import router as api

    usuario = Usuario(
        "u",
        "s",
        "org",
        "",
        "",
        ("SUPERVISOR",),
        ("cuentas-ver-numero",),
        id_interno=7,
        id_agencia="001",
    )
    permisos = {"cuentas.consultar"}
    monkeypatch.setattr(
        api.funciones, "efectivos", lambda _: SimpleNamespace(funciones=permisos)
    )
    monkeypatch.setattr(api.entidad, "id_actual", lambda: 2)
    monkeypatch.setattr(
        api.service,
        "obtener_cuenta",
        lambda *_a, **_kw: SimpleNamespace(numero_cuenta="0012345678"),
    )
    monkeypatch.setattr(api, "agencia_de_consulta", lambda *_: "001")
    verificar = MagicMock(return_value=False)
    monkeypatch.setattr(api.mfa, "verificar", verificar)
    motor = MagicMock()
    monkeypatch.setattr(api, "get_engine", lambda _: motor)
    escribir = MagicMock()
    monkeypatch.setattr(api.audit, "registrar_en_transaccion", escribir)
    respuesta = Response()

    def revelar():
        return api.revelar_numero(
            42,
            api.PruebaNumero.model_validate(
                {"idDesafio": "reto", "codigo": "123456", "comprobante": "prueba"}
            ),
            usuario,
            MagicMock(),
            respuesta,
            Request({"type": "http", "headers": []}),
        )

    with pytest.raises(HTTPException) as denegado:
        revelar()
    assert denegado.value.status_code == 403
    verificar.assert_not_called()
    permisos.add("cuentas.verNumero")
    with pytest.raises(HTTPException):
        revelar()
    assert escribir.call_args.args[1].resultado == "Fallido"
    verificar.return_value = True
    # REQ cruce K-DES-09
    # REQ asvs 15.3.1
    assert revelar().model_dump(by_alias=True) == {
        "idCuenta": 42,
        "numeroCuenta": "0012345678",
    }
    assert verificar.call_args.args[2] == "2:42"
    assert respuesta.headers["cache-control"] == "no-store"
    assert escribir.call_args.args[1].resultado == "Exitoso"
    assert "0012345678" not in repr(escribir.call_args)
    escribir.side_effect = RuntimeError("sin bitácora")
    with pytest.raises(RuntimeError):
        revelar()
