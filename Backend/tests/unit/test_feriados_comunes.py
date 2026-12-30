"""PAR-I03 (#865): un feriado nacional se escribe una vez y queda en cada cooperativa.

Sin BD: el repositorio guarda en memoria los datos de cada cooperativa. La reversión real
se prueba en tests/integration/test_par_i03_comunes_sql.py.
"""

import json
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.api.errors import problema
from app.core.database import entidad
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, usuario_actual
from app.main import app
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.repository import FechaModificable
from app.modules.parametros import comunes, feriados
from app.modules.parametros import feriados_repository as repo
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles

BASE = "/api/v1/parametros/feriados"
PROPIA = entidad._UNICA.id
OTRA, SIN_CALENDARIO = 41, 42
AJENA = "OTRA_COOPERATIVA_LO_IMPIDE"
DIA = date(2026, 12, 28)
ALTA = {"nombre": "Feriado", "fechaDesde": "2026-12-28", "fechaHasta": "2026-12-28"}


class Cooperativa:
    def __init__(self, calendario: bool = True) -> None:
        self.feriados: dict[int, dict[str, Any]] = {}
        self.dias = (
            {DIA + timedelta(days=n): None for n in range(4)} if calendario else {}
        )
        self.motivo: str | None = None
        self.nombre_repetido = False

    @property
    def marcados(self) -> list[date]:
        return [dia for dia, id_ in self.dias.items() if id_ is not None]


class Base:
    def __init__(self) -> None:
        self.nacionales: dict[int, dict[str, Any]] = {}
        self.cooperativas: dict[int, Any] = {
            PROPIA: Cooperativa(),
            OTRA: Cooperativa(),
            SIN_CALENDARIO: Cooperativa(calendario=False),
        }
        self.siguiente = 100
        self.conn = MagicMock()
        self.conn.begin.return_value.__exit__.return_value = False

    @property
    def actual(self) -> Any:
        return self.cooperativas[entidad.id_actual()]

    def _id(self) -> int:
        self.siguiente += 1
        return self.siguiente

    def insertar_nacional(self, _: Any, datos: dict[str, Any]) -> int:
        id_ = self._id()
        self.nacionales[id_] = dict(datos)
        return id_

    def insertar_copia(self, _: Any, id_nacional: int) -> int:
        if self.actual.nombre_repetido:
            raise IntegrityError("", {}, Exception("(2627) UQ_Feriado_Nombre_Desde"))
        id_ = self._id()
        self.actual.feriados[id_] = self.nacionales[id_nacional] | {
            "enlace": id_nacional
        }
        return id_

    def insertar(self, _: Any, datos: dict[str, Any]) -> int:
        id_ = self._id()
        self.actual.feriados[id_] = datos | {"enlace": None}
        return id_

    def eliminar_nacional(self, _: Any, id_nacional: int) -> None:
        # FK_Feriado_FeriadoNacional: no puede quedar ninguna copia
        for coop in self.cooperativas.values():
            assert all(f["enlace"] != id_nacional for f in coop.feriados.values())
        del self.nacionales[id_nacional]

    def id_de_la_copia(self, _: Any, id_nacional: int) -> int | None:
        copias = [
            i for i, f in self.actual.feriados.items() if f["enlace"] == id_nacional
        ]
        return copias[0] if copias else None

    def eventos(self) -> list[dict[str, Any]]:
        return [
            json.loads(a.args[1]["contenido"])
            for a in self.conn.execute.call_args_list
            if "INSERT Auditoria.EventoPendiente" in str(a.args[0])
        ]


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch) -> Base:
    b = Base()
    todas = [entidad.Entidad(i, f"org_{i}", i != OTRA) for i in b.cooperativas]
    monkeypatch.setattr(entidad, "_leer_registro", lambda: todas)
    monkeypatch.setattr(comunes, "_nombre", lambda id_: f"Cooperativa {id_}")
    monkeypatch.setattr(contabilidad, "bloquear_contabilizacion", lambda conn: None)
    monkeypatch.setattr(
        contabilidad,
        "fecha_modificable",
        lambda conn, dia: FechaModificable(b.actual.motivo is None, b.actual.motivo),
    )

    def solape(_: Any, desde: date, hasta: date, excepto: int | None) -> bool:
        return any(
            f["fecha_desde"] <= hasta and f["fecha_hasta"] >= desde and i != excepto
            for i, f in b.actual.feriados.items()
            if f["id_ciudad"] is None
        )

    dobles: dict[str, Any] = {
        "hay_nacionales_comunes": lambda conn: True,
        "enlace_nacional": lambda conn, id_: b.actual.feriados.get(id_, {}).get(
            "enlace"
        ),
        "bloquear_nacional": lambda conn, id_: b.nacionales.get(id_),
        "insertar_nacional": b.insertar_nacional,
        "actualizar_nacional": lambda conn, id_, datos: b.nacionales[id_].update(datos),
        "eliminar_nacional": b.eliminar_nacional,
        "id_de_la_copia": b.id_de_la_copia,
        "insertar_copia": b.insertar_copia,
        "hay_calendario": lambda conn: bool(b.actual.dias),
        "bloquear": lambda conn, id_: dict(b.actual.feriados[id_]),
        "insertar": b.insertar,
        "actualizar": lambda conn, id_, datos: b.actual.feriados[id_].update(datos),
        "eliminar": lambda conn, id_: int(b.actual.feriados.pop(id_, None) is not None),
        "hay_solape_nacional": solape,
        "hay_solape_local": lambda *_: False,
        "dias_del_calendario": lambda conn, desde, hasta: {
            dia: {"es_feriado": id_ is not None, "id_feriado": id_}
            for dia, id_ in b.actual.dias.items()
            if desde <= dia <= hasta
        },
        "dias_marcados_por": lambda conn, id_, desde, hasta: {
            dia for dia, marca in b.actual.dias.items() if marca == id_
        },
        "marcar_dia": lambda conn, dia, id_: b.actual.dias.update({dia: id_}) or 1,
        "desmarcar_dia": lambda conn, dia: b.actual.dias.update({dia: None}) or 1,
        "fecha_contable_vigente": lambda conn: date(2026, 12, 2),
    }
    for nombre, doble in dobles.items():
        monkeypatch.setattr(repo, nombre, doble)
    monkeypatch.setattr(feriados, "existe_ciudad", lambda conn, id_: True)
    return b


@pytest.fixture
def plataforma(monkeypatch: pytest.MonkeyPatch) -> list[int | None]:
    """Quien escribe es administrador de plataforma; anota a quién se le exigió."""
    exigidos: list[int | None] = []
    monkeypatch.setattr(feriados, "exigir_administrador_plataforma", exigidos.append)
    return exigidos


@pytest.fixture
def client(base: Base) -> Iterator[TestClient]:
    def sesion() -> Usuario:
        entidad.fijar(entidad._UNICA)
        return usuario_con_roles("CONTADOR")

    app.dependency_overrides[cooperativa] = lambda: base.conn
    simular_sesion(app)
    app.dependency_overrides[usuario_actual] = sesion
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_un_nacional_se_escribe_una_vez_y_queda_en_todas(
    client: TestClient, base: Base, plataforma: list[int | None]
) -> None:
    alta = client.post(BASE, json=ALTA)

    assert alta.status_code == 201
    id_ = alta.json()["idFeriado"]
    propia, otra, nueva = base.cooperativas.values()
    # El número de la respuesta es el de la cooperativa de quien lo registra
    assert list(propia.feriados) == [id_]
    assert (propia.marcados, otra.marcados) == ([DIA], [DIA])
    # Una cooperativa sin calendario lo recibe después, con su siembra
    assert (len(base.nacionales), len(otra.feriados), nueva.feriados) == (1, 1, {})

    cambio = client.patch(
        f"{BASE}/{id_}", json={"fechaDesde": "2026-12-29", "fechaHasta": "2026-12-30"}
    )

    assert (cambio.status_code, cambio.json()["idFeriado"]) == (200, id_)
    nuevos = [DIA + timedelta(days=1), DIA + timedelta(days=2)]
    assert (propia.marcados, otra.marcados) == (nuevos, nuevos)
    assert [n["fecha_hasta"] for n in base.nacionales.values()] == [nuevos[1]]

    baja = client.delete(f"{BASE}/{id_}")

    assert baja.status_code == 204
    assert (base.nacionales, propia.feriados, otra.feriados) == ({}, {}, {})
    assert (propia.marcados, otra.marcados) == ([], [])
    assert plataforma == [USUARIO.id_interno] * 3
    # Un evento por cambio, con cuántas cooperativas alcanzó
    assert [e["descripcion"].split(" ", 1)[1] for e in base.eventos()] == [
        "accion=alta dias_marcados=1 dias_desmarcados=0 cooperativas=2",
        "accion=edicion dias_marcados=2 dias_desmarcados=1 cooperativas=2",
        "accion=baja dias_marcados=0 dias_desmarcados=2 cooperativas=2",
    ]


def test_solo_plataforma_escribe_un_nacional(
    client: TestClient, base: Base, monkeypatch: pytest.MonkeyPatch
) -> None:
    def negar(_: int | None) -> None:
        raise problema(403, "SIN_PERMISO", "Exige un administrador de plataforma.")

    monkeypatch.setattr(feriados, "exigir_administrador_plataforma", negar)
    nacional = {
        "nombre": "Navidad",
        "fecha_desde": DIA,
        "fecha_hasta": DIA,
        "id_ciudad": None,
    }
    base.nacionales[7] = nacional
    base.cooperativas[PROPIA].feriados[9] = nacional | {"enlace": 7}

    otro_dia = ALTA | {"fechaDesde": "2026-12-30", "fechaHasta": "2026-12-30"}
    respuestas = [
        client.post(BASE, json=otro_dia),
        client.patch(f"{BASE}/9", json={"nombre": "Otro"}),
        client.delete(f"{BASE}/9"),
    ]

    assert [(r.status_code, r.json()["code"]) for r in respuestas] == [
        (403, "SIN_PERMISO")
    ] * 3
    assert base.nacionales == {7: nacional}
    # El de una ciudad sigue siendo de cada cooperativa, con los roles de siempre
    local = client.post(BASE, json=otro_dia | {"idCiudad": 17})
    assert local.status_code == 201
    assert client.delete(f"{BASE}/{local.json()['idFeriado']}").status_code == 204
    assert len(base.eventos()) == 2


@pytest.mark.usefixtures("plataforma")
@pytest.mark.parametrize(
    ("cierra", "repite", "codigo", "inicio"),
    [
        ([OTRA], [], AJENA, "Cooperativa 41: "),
        ([], [OTRA], AJENA, "Cooperativa 41: Ya existe un feriado"),
        # Si también lo impide la suya, se explica con la suya
        ([PROPIA, OTRA], [], "DIA_CERRADO", "El "),
        ([PROPIA], [], "DIA_CERRADO", "El "),
    ],
)
def test_si_una_lo_impide_no_queda_en_ninguna(
    client: TestClient,
    base: Base,
    cierra: list[int],
    repite: list[int],
    codigo: str,
    inicio: str,
) -> None:
    for id_ in cierra:
        base.cooperativas[id_].motivo = "DIA_CERRADO"
    for id_ in repite:
        base.cooperativas[id_].nombre_repetido = True

    r = client.post(BASE, json=ALTA)

    assert (r.status_code, r.json()["code"]) == (409, codigo)
    assert r.json()["detail"].startswith(inicio)
    assert base.eventos() == []
    # La transacción terminó con error: se revierte entera
    assert base.conn.begin.return_value.__exit__.call_args.args[0] is not None


@pytest.mark.usefixtures("plataforma")
def test_sin_el_registro_de_cooperativas_no_se_escribe(
    client: TestClient, base: Base, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(entidad, "_leer_registro", MagicMock(side_effect=OSError))

    r = client.post(BASE, json=ALTA)

    assert (r.status_code, r.json()["code"]) == (503, "COOPERATIVAS_NO_DISPONIBLES")
    assert (base.eventos(), base.cooperativas[PROPIA].feriados) == ([], {})


@pytest.mark.parametrize(
    ("fila", "esperado"),
    [
        ({"Nombre": "Cooperativa Norte"}, "Cooperativa Norte"),
        (None, "Otra cooperativa"),
        (OperationalError("", {}, Exception()), "Otra cooperativa"),
    ],
)
def test_el_nombre_de_la_que_lo_impide(
    monkeypatch: pytest.MonkeyPatch, fila: Any, esperado: str
) -> None:
    leer = (
        MagicMock(side_effect=fila)
        if isinstance(fila, Exception)
        else MagicMock(return_value=fila)
    )
    monkeypatch.setattr(comunes, "get_engine", MagicMock())
    monkeypatch.setattr(comunes.plataforma, "obtener", leer)

    assert comunes._nombre(OTRA) == esperado
