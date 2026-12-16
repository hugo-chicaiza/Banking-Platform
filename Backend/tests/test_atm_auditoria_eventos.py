"""Eventos ATM de acceso, cambio de PIN y consulta del personal: sin datos sensibles."""
# pyright: reportArgumentType=false

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.security.auth import Usuario
from app.modules.atm import auditoria


@pytest.fixture
def eventos(monkeypatch):
    lista = []
    monkeypatch.setattr(auditoria.audit, "registrar", lista.append)
    return lista


def _terminal():
    return SimpleNamespace(codigo_atm="ATM00001", audit_user_id=7)


def _fallo(codigo):
    return HTTPException(401, detail={"code": codigo})


def test_auth_fallida_registra_motivo_sin_secretos(eventos):
    auditoria.auth_fallida(_terminal(), _fallo("PIN_INCORRECTO"), "10.0.0.1")
    e = eventos[0]
    assert (e.accion, e.resultado, e.ip, e.canal) == (
        "ATM_AUTH_FALLIDA",
        "Fallido",
        "10.0.0.1",
        "ATM",
    )
    assert e.descripcion == "atm=ATM00001 motivo=PIN_INCORRECTO"
    assert e.usuario == 7


def test_pin_bloqueado_es_bloqueo(eventos):
    auditoria.auth_fallida(_terminal(), _fallo("PIN_BLOQUEADO"), None)
    assert eventos[0].accion == "ATM_AUTH_BLOQUEO"


def test_cambio_pin_exitoso_y_fallido(eventos):
    auditoria.cambio_pin(_terminal(), "10.0.0.1")
    auditoria.cambio_pin(_terminal(), "10.0.0.1", _fallo("PIN_DEBIL"))
    assert [e.resultado for e in eventos] == ["Exitoso", "Fallido"]
    assert "motivo=PIN_DEBIL" in eventos[1].descripcion
    assert all(e.accion == "ATM_CAMBIO_PIN" for e in eventos)


def test_consulta_del_personal(eventos):
    usuario = Usuario("user_1", "sid", None, "S", "s@x.invalid", ("SUPERVISOR",), ())
    auditoria.consulta(usuario, "10.0.0.2", "cuadres")
    e = eventos[0]
    assert (e.accion, e.resultado) == ("ATM_CONSULTA", "Exitoso")
    assert e.descripcion == "usuario=user_1 consulta=cuadres"


def test_migracion_cubre_eventos_y_reglas_emitidos():
    base = Path(__file__).parent.parent / "migrations" / "seguridad"
    sql = (base / "202612151000_atm_auditoria_eventos_reglas.up.sql").read_text(
        encoding="utf-8"
    )
    for codigo in (
        "ATM_CUADRE",
        "ATM_CAMBIO_PIN",
        "ATM_AUTH_FALLIDA",
        "ATM_AUTH_BLOQUEO",
        "ATM_CONSULTA",
        "ATM_CUADRE_DIFERENCIA",
        "ATM_REVERSOS_REPETIDOS",
        "ATM_AUTH_FALLIDA_RAFAGA",
        "ATM_FUERA_DE_SERVICIO",
    ):
        assert f"'{codigo}'" in sql
    assert (base / "202612151000_atm_auditoria_eventos_reglas.down.sql").exists()


def _auditar_con(excepcion, eventos):
    from app.modules.atm.auditoria import auditar_atm
    from tests.caja_contexto import usuario

    with (
        pytest.raises(type(excepcion)),
        auditar_atm("X", "T", usuario("CAJERO"), "127.0.0.1", "atm=1"),
    ):
        raise excepcion
    return eventos[-1].descripcion


def test_auditar_atm_excepcion_inesperada_es_error_interno(eventos) -> None:
    desc = _auditar_con(RuntimeError("secreto interno"), eventos)
    assert desc.endswith("motivo=ERROR_INTERNO")
    assert "RuntimeError" not in desc and "secreto" not in desc


def test_auditar_atm_http_exception_conserva_su_codigo(eventos) -> None:
    desc = _auditar_con(_fallo("SALDO_INSUFICIENTE"), eventos)
    assert desc.endswith("motivo=SALDO_INSUFICIENTE")
