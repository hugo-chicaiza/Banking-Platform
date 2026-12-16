"""E10-03: revisiÃ³n y cierre con resoluciÃ³n de cuadres ATM con diferencia."""

from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.atm import cuadres

FILA = {
    "IdCuadreATM": 7,
    "IdATM": 1,
    "FechaContable": None,
    "SaldoInicial": 100,
    "TotalDepositos": 0,
    "TotalRetiros": 0,
    "SaldoFinalTeorico": 100,
    "SaldoFinalFisico": 90,
    "Diferencia": -10,
    "ConteoMaquina": None,
    "EstadoCuadre": "CON_DIFERENCIA",
    "Observaciones": "x",
    "IdUsuarioResponsable": 1,
    "IdAutorizadoPor": 2,
    "FechaHoraCuadre": datetime(2026, 12, 1),
    "IdAgencia": "001",
    "IdFechaContable": 5,
    "ResolucionCierre": None,
    "IdCerradoPor": None,
    "FechaHoraCierre": None,
}


@pytest.fixture
def ctx(monkeypatch):
    aud = SimpleNamespace(id_registro=None, detalle=None, confirmar=MagicMock())

    @contextmanager
    def auditar(*a, **k):
        yield aud

    monkeypatch.setattr(cuadres, "auditar_atm", auditar)
    monkeypatch.setattr(cuadres, "_alcance", lambda *a: None)
    monkeypatch.setattr(cuadres.nucleo, "reloj", lambda c: datetime(2026, 12, 2))
    conn = MagicMock()
    conn.execute.return_value.rowcount = 1
    estado = {"fila": dict(FILA)}
    monkeypatch.setattr(cuadres, "_leer", lambda c, i, bloquear=False: estado["fila"])
    return conn, aud, estado


def _codigo(exc):
    return exc.value.detail["code"] if isinstance(exc.value.detail, dict) else None


def test_iniciar_revision_ok(ctx):
    conn, aud, _estado = ctx
    out = cuadres.iniciar_revision(conn, MagicMock(), 3, 7, "1.1.1.1")
    assert out.id_cuadre_atm == 7
    assert aud.confirmar.call_args.kwargs["cambios"]["estado"] == "EN_REVISION"
    assert "EstadoCuadre = :desde" in str(conn.execute.call_args[0][0])


@pytest.mark.parametrize(
    "estado_ini", ["PENDIENTE_ARQUEO", "CUADRADO", "EN_REVISION", "CERRADO", "ANULADO"]
)
def test_revision_solo_desde_con_diferencia(ctx, estado_ini):
    conn, _, estado = ctx
    estado["fila"]["EstadoCuadre"] = estado_ini
    with pytest.raises(HTTPException) as exc:
        cuadres.iniciar_revision(conn, MagicMock(), 3, 7, "ip")
    assert exc.value.status_code == 409


def test_cierre_ok_guarda_resolucion(ctx):
    conn, aud, estado = ctx
    estado["fila"]["EstadoCuadre"] = "EN_REVISION"
    cuadres.cerrar(
        conn,
        MagicMock(),
        3,
        7,
        cuadres.CuadreATMCierre(resolucion="  Faltante justificado  "),
        "ip",
    )
    params = conn.execute.call_args[0][1]
    assert params["res"] == "Faltante justificado" and params["actor"] == 3
    assert aud.confirmar.call_args.kwargs["cambios"]["estado"] == "CERRADO"


def test_cierre_exige_persona_distinta_del_arqueo(ctx):
    conn, _, estado = ctx
    estado["fila"]["EstadoCuadre"] = "EN_REVISION"
    with pytest.raises(HTTPException) as exc:
        cuadres.cerrar(
            conn,
            MagicMock(),
            2,
            7,
            cuadres.CuadreATMCierre(resolucion="ResoluciÃ³n vÃ¡lida"),
            "ip",
        )
    assert exc.value.status_code == 409
    conn.execute.assert_not_called()


def test_cierre_solo_desde_en_revision(ctx):
    conn, _, _ = ctx
    with pytest.raises(HTTPException) as exc:
        cuadres.cerrar(
            conn,
            MagicMock(),
            3,
            7,
            cuadres.CuadreATMCierre(resolucion="ResoluciÃ³n vÃ¡lida"),
            "ip",
        )
    assert exc.value.status_code == 409


def test_concurrencia_otra_sesion_gano(ctx):
    conn, _, _ = ctx
    conn.execute.return_value.rowcount = 0
    with pytest.raises(HTTPException) as exc:
        cuadres.iniciar_revision(conn, MagicMock(), 3, 7, "ip")
    assert exc.value.status_code == 409


def test_cuadre_inexistente(ctx):
    conn, _, estado = ctx
    estado["fila"] = None
    with pytest.raises(HTTPException) as exc:
        cuadres.iniciar_revision(conn, MagicMock(), 3, 7, "ip")
    assert exc.value.status_code == 404


@pytest.mark.parametrize("valor", ["", "   ", "corto", "x" * 501, 5])
def test_resolucion_estricta(valor):
    with pytest.raises(ValidationError):
        cuadres.CuadreATMCierre(resolucion=valor)


def test_resolucion_rechaza_campos_extra():
    with pytest.raises(ValidationError):
        cuadres.CuadreATMCierre.model_validate(
            {"resolucion": "ResoluciÃ³n vÃ¡lida", "estado": "CERRADO"}
        )
