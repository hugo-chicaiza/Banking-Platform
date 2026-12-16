"""E4-08 (#386): sin asiento de apertura ni confirmación no se mueve dinero."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.core.database.db import cooperativa
from app.core.migraciones.archivos import NOMBRE, lotes
from app.core.security import operador
from app.main import app
from app.modules.contabilidad import apertura, asientos, repository, service
from app.modules.parametros import general
from app.modules.parametros import service as parametros
from tests.sesion import simular_sesion, usuario_con_roles

_RUTA = "/api/v1/contabilidad/apertura/confirmacion"
_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_OPERACION = asientos.OperacionContable(
    codigo_plantilla="CAJA_DEPOSITO",
    clave_evento="CAJA_DEPOSITO:1",
    id_agencia="001",
    id_fecha_contable=2,
    id_usuario=3,
    fecha_hora=datetime(2026, 12, 15, 10),
    importes={"PRINCIPAL": Decimal("100.00")},
    id_transaccion=1,
)


def _estado(monkeypatch, registrada: bool, confirmada: bool) -> None:
    monkeypatch.setattr(
        repository, "estado_apertura", lambda c, p: (registrada, confirmada)
    )


@pytest.fixture
def motor(monkeypatch):
    """Motor contable detenido justo después del control de apertura."""
    monkeypatch.setattr(repository, "bloquear_contabilizacion", Mock())
    buscar = Mock(return_value=None)
    monkeypatch.setattr(repository, "buscar_asiento_evento", buscar)
    monkeypatch.setattr(repository, "obtener_por_id", Mock(return_value=None))
    return buscar


def _generar(operacion=_OPERACION):
    with create_engine("sqlite://").begin() as conn:
        return asientos.generar_asiento(conn, operacion)


def test_operacion_sin_apertura_ni_confirmacion_se_rechaza(motor, monkeypatch):
    _estado(monkeypatch, False, False)

    with pytest.raises(HTTPException) as error:
        _generar()

    assert error.value.status_code == 409
    assert "APERTURA_REQUERIDA" in str(error.value.detail)


@pytest.mark.parametrize("estado", [(True, False), (False, True)])
def test_con_apertura_o_confirmacion_sigue_al_calendario(motor, monkeypatch, estado):
    _estado(monkeypatch, *estado)

    with pytest.raises(asientos.ErrorContable, match="período abierto"):
        _generar()


def test_reintento_de_una_operacion_ya_contabilizada_no_se_bloquea(motor, monkeypatch):
    _estado(monkeypatch, False, False)
    huellas = []

    class _Igual(str):
        __hash__ = str.__hash__

        def __ne__(self, otra):
            huellas.append(otra)
            return False

    motor.return_value = {
        "IdAsientoContable": 10,
        "HuellaEventoContable": _Igual("x"),
        "Estado": "CONTABILIZADO",
    }

    assert _generar(replace(_OPERACION)) == 10
    assert huellas


def test_boveda_sin_plantilla_versionada_tambien_se_rechaza(monkeypatch):
    _estado(monkeypatch, False, False)
    monkeypatch.setattr(repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(
        repository,
        "periodo_boveda",
        Mock(return_value={"estado": "ABIERTO", "fecha": datetime(2026, 12, 15)}),
    )
    monkeypatch.setattr(repository, "dia_cerrado", Mock(return_value=False))
    plantilla = Mock()
    monkeypatch.setattr(repository, "plantilla_boveda", plantilla)

    with pytest.raises(HTTPException) as error:
        service.contabilizar_boveda(
            MagicMock(),
            agencia="001",
            tipo="Provision",
            naturaleza="I",
            monto=Decimal("10.00"),
            movimiento=5,
            actor=3,
            ahora=datetime(2026, 12, 15, 10),
            fecha_contable=2,
            usar_version=False,
        )

    assert "APERTURA_REQUERIDA" in str(error.value.detail)
    plantilla.assert_not_called()


@pytest.fixture
def confirmar(monkeypatch):
    conn = MagicMock()
    conn.begin.return_value.__exit__.return_value = False
    monkeypatch.setattr(repository, "bloquear_contabilizacion", Mock())
    programar = Mock(return_value=77)
    monkeypatch.setattr(general, "programar", programar)
    monkeypatch.setattr(parametros, "hoy", lambda: datetime(2026, 12, 15).date())
    evento = Mock()
    monkeypatch.setattr(operador, "encolar_evento", evento)
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app), programar, evento
    app.dependency_overrides.clear()


def test_confirmar_guarda_el_parametro_y_el_evento(confirmar, monkeypatch):
    cliente, programar, evento = confirmar
    _estado(monkeypatch, False, False)

    assert cliente.post(_RUTA).status_code == 204

    assert programar.call_args.args[1:3] == (apertura.PARAMETRO, "true")
    assert evento.call_args.kwargs["codigo"] == "CON_APERTURA"
    assert evento.call_args.kwargs["id_objetivo"] == "77"


@pytest.mark.parametrize(
    ("estado", "codigo"),
    [
        ((True, False), "APERTURA_YA_REGISTRADA"),
        ((False, True), "APERTURA_YA_CONFIRMADA"),
    ],
)
def test_no_se_confirma_si_ya_esta_resuelto(confirmar, monkeypatch, estado, codigo):
    cliente, programar, evento = confirmar
    _estado(monkeypatch, *estado)

    r = cliente.post(_RUTA)

    assert (r.status_code, r.json()["code"]) == (409, codigo)
    programar.assert_not_called()
    evento.assert_not_called()


@pytest.mark.parametrize(
    ("estado", "requerida"),
    [((False, False), True), ((True, False), False), ((False, True), False)],
)
def test_consulta_del_estado(confirmar, monkeypatch, estado, requerida):
    cliente, programar, _ = confirmar
    _estado(monkeypatch, *estado)
    simular_sesion(app, usuario_con_roles("AUDITOR"))

    r = cliente.get(_RUTA.removesuffix("/confirmacion"))

    assert r.status_code == 200
    assert r.json() == {
        "asientoRegistrado": estado[0],
        "inicioConfirmado": estado[1],
        "requerida": requerida,
    }
    programar.assert_not_called()


def test_un_cajero_no_consulta_el_estado(confirmar, monkeypatch):
    _estado(monkeypatch, True, False)
    simular_sesion(app, usuario_con_roles("CAJERO"))

    assert confirmar[0].get(_RUTA.removesuffix("/confirmacion")).status_code == 403


def test_un_auditor_no_confirma(confirmar, monkeypatch):
    cliente, programar, _ = confirmar
    _estado(monkeypatch, False, False)
    simular_sesion(app, usuario_con_roles("AUDITOR"))

    assert cliente.post(_RUTA).status_code == 403
    programar.assert_not_called()


@pytest.mark.parametrize(
    ("ruta", "texto"),
    [
        (
            "cooperativa/202612162110_contabilidad_inicio_sin_apertura",
            f"'{apertura.PARAMETRO}'",
        ),
        ("seguridad/202612162111_contabilidad_evento_apertura", "'CON_APERTURA'"),
    ],
)
def test_migraciones(ruta, texto):
    for sufijo in (".up.sql", ".down.sql"):
        archivo = _MIGRACIONES / f"{ruta}{sufijo}"
        sql = archivo.read_text(encoding="utf-8")
        assert NOMBRE.match(archivo.name.replace(".down.", ".up."))
        assert len(list(lotes(sql))) == 1
        assert sql.index("SESSION_CONTEXT(N'migration_database')") < sql.index(texto)
