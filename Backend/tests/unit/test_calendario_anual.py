"""E4-05 (#2357): generar el año siguiente del calendario contable.

Sin BD: el repositorio recuerda la última fecha cargada. El SQL se prueba en
tests/integration/test_e405_calendario_anual_sql.py.
"""

import json
from collections.abc import Iterator
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import audit
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import calendario_anual_repository as repo
from app.modules.contabilidad import repository
from tests.sesion import simular_sesion, usuario_con_roles

URL = "/api/v1/contabilidad/calendario"


class Base:
    def __init__(self) -> None:
        self.ultima: date | None = date(2027, 12, 31)
        self.feriados = {2028: 10}
        self.pasos: list[str] = []
        self.fallos: list[Any] = []
        self.conn = MagicMock()
        self.conn.begin.return_value.__exit__.return_value = False

    def dias(self, _: Any, anio: int, ultima: date) -> None:
        assert ultima == self.ultima
        self.pasos.append(f"dias {anio}")
        self.ultima = date(anio, 12, 31)

    def resumen(self, _: Any, anio: int) -> dict[str, int]:
        dias = (date(anio + 1, 1, 1) - date(anio, 1, 1)).days
        return {
            "dias": dias,
            "dias_contables": 250,
            "dias_feriados": 11,
            "periodos": 12,
        }

    def eventos(self) -> list[str]:
        return [
            json.loads(a.args[1]["contenido"])["descripcion"]
            for a in self.conn.execute.call_args_list
            if "INSERT Auditoria.EventoPendiente" in str(a.args[0])
        ]


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch) -> Base:
    b = Base()
    for nombre, doble in {
        "ultima_fecha": lambda _: b.ultima,
        "contar_feriados_nacionales": lambda _, anio: b.feriados.get(anio, 0),
        "insertar_dias": b.dias,
        "insertar_periodos": lambda _, anio: b.pasos.append(f"periodos {anio}"),
        "resumen": b.resumen,
    }.items():
        monkeypatch.setattr(repo, nombre, doble)
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda _: b.pasos.append("bloqueo")
    )
    monkeypatch.setattr(audit, "registrar", b.fallos.append)
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda _: SimpleNamespace(alcance_global=True, acceso_todas_agencias=False),
    )
    return b


@pytest.fixture
def client(base: Base) -> Iterator[TestClient]:
    app.dependency_overrides[cooperativa] = lambda: base.conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_genera_el_anio_que_sigue_y_repetirlo_no_cambia_nada(
    client: TestClient, base: Base
) -> None:
    assert client.get(URL).json() == {
        "ultimaFecha": "2027-12-31",
        "siguienteAnio": 2028,
        "feriadosNacionales": 10,
        "impedimento": None,
    }

    alta = client.post(f"{URL}/2028")

    assert alta.status_code == 201
    assert alta.json() == {
        "anio": 2028,
        "dias": 366,  # bisiesto
        "diasContables": 250,
        "diasFeriados": 11,
        "periodos": 12,
    }
    assert base.pasos == ["bloqueo", "dias 2028", "periodos 2028"]
    (evento,) = base.eventos()
    assert "anio=2028 dias=366 dias_feriados=11" in evento

    otra = client.post(f"{URL}/2028")

    assert (otra.status_code, otra.json()["code"]) == (409, "CALENDARIO_EXISTENTE")
    assert base.pasos == ["bloqueo", "dias 2028", "periodos 2028", "bloqueo"]
    assert len(base.eventos()) == 1
    assert [f.resultado for f in base.fallos] == ["Fallido"]


@pytest.mark.parametrize(
    ("ultima", "feriados", "anio", "codigo", "impedimento"),
    [
        (date(2027, 12, 31), 10, 2027, "CALENDARIO_EXISTENTE", None),
        (date(2027, 12, 31), 10, 2029, "CALENDARIO_NO_CONSECUTIVO", None),
        (date(2027, 12, 31), 0, 2028, *["FERIADOS_SIN_REGISTRAR"] * 2),
        (date(2027, 11, 30), 10, 2028, *["CALENDARIO_INCOMPLETO"] * 2),
        (None, 10, 2028, *["CALENDARIO_SIN_BASE"] * 2),
    ],
)
def test_lo_que_impide_generar(
    client: TestClient,
    base: Base,
    ultima: date | None,
    feriados: int,
    anio: int,
    codigo: str,
    impedimento: str | None,
) -> None:
    base.ultima, base.feriados = ultima, {2028: feriados}

    assert client.get(URL).json()["impedimento"] == impedimento
    respuesta = client.post(f"{URL}/{anio}")

    assert (respuesta.status_code, respuesta.json()["code"]) == (409, codigo)
    assert base.pasos == ["bloqueo"]
    assert base.eventos() == []


def test_si_no_queda_completo_no_se_confirma(
    client: TestClient, base: Base, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        repo, "resumen", lambda *_: base.resumen(None, 2028) | {"dias": 365}
    )
    assert client.post(f"{URL}/2028").status_code == 500
    assert base.eventos() == []


@pytest.mark.parametrize("rol", ["CAJERO", "ASESOR", "AUDITOR"])
def test_otros_roles_no_entran(client: TestClient, base: Base, rol: str) -> None:
    simular_sesion(app, usuario_con_roles(rol))
    assert client.get(URL).status_code == 403
    assert client.post(f"{URL}/2028").status_code == 403
    assert base.pasos == []
