"""Series de tasas e índices: alta, carga, corrección e historial (PAR-I03, #867).

Sin BD: la conexión responde a las consultas del módulo con las tablas en memoria. Las
consultas reales se prueban en tests/integration/test_par_i03_migracion_sql.py.
"""

import json
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from app.core.database.db import cooperativa
from app.core.security import audit
from app.main import app
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.router import actual
from app.modules.parametros import mantenimiento, series, series_api
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles

BASE = "/api/v1/parametros/series-indices"
VALORES = f"{BASE}/TASA_PASIVA/valores"
HOY = date(2026, 12, 28)
SERIE = {
    "codigo": "TASA_PASIVA",
    "nombre": "Tasa pasiva referencial",
    "unidad": "PORCENTAJE",
    "periodicidad": "MENSUAL",
    "fuente": "Banco Central del Ecuador",
}
TRES = [
    {"fecha": "2026-10-01", "valor": 7.1},
    {"fecha": "2026-11-01", "valor": 7.25},
    {"fecha": "2026-12-01", "valor": 7.4},
]


class Base:
    def __init__(self) -> None:
        self.instalada = True
        self.unidad = "PORCENTAJE"
        self.series = {"TASA_PASIVA"}
        self.valores: list[dict[str, Any]] = []
        self.altas: list[dict[str, Any]] = []
        self.eventos: list[dict[str, Any]] = []
        self.consultas: list[tuple[str, dict[str, Any]]] = []
        self.conn = MagicMock(spec=Connection)
        self.conn.begin.return_value.__exit__.return_value = False
        self.conn.in_transaction.return_value = True
        self.conn.execute.side_effect = self._ejecutar

    def registrar(self, fecha: date, valor: str, revision: int = 1) -> None:
        self.valores.append(
            {"Fecha": fecha, "Valor": Decimal(valor), "Revision": revision}
        )

    def _ejecutar(self, consulta: Any, params: dict[str, Any] | None = None) -> Any:
        sql, params, resultado = str(consulta), params or {}, MagicMock()
        self.consultas.append((sql, params))
        if "OBJECT_ID" in sql:
            resultado.scalar.return_value = 1 if self.instalada else None
        elif "INSERT Auditoria.EventoPendiente" in sql:
            self.eventos.append(json.loads(params["contenido"]))
        elif "INSERT Parametros.SerieIndiceValor" in sql:
            self.altas += json.loads(params["filas"])
        elif "INSERT Parametros.SerieIndice" in sql:
            if params["codigo"] in self.series:
                raise IntegrityError("", {}, Exception("(2627) UQ_SerieIndice_Codigo"))
            self.series.add(params["codigo"])
        elif "OUTER APPLY" in sql:
            resultado.mappings.return_value = [
                SERIE | {"ultima_fecha": HOY, "ultimo_valor": Decimal("7.40000000")}
            ]
        elif "WHERE Codigo = :codigo" in sql:
            resultado.mappings.return_value.first.return_value = (
                {"id_serie": 5, "unidad": self.unidad}
                if params["codigo"] in self.series
                else None
            )
        elif "COUNT(DISTINCT Fecha)" in sql:
            resultado.scalar_one.return_value = 3
        elif "OFFSET" in sql:
            resultado.mappings.return_value = [
                {
                    "fecha": date(2026, 12, 1),
                    "valor": Decimal("7.40000000"),
                    "revision": 2,
                    "CreadoPor": sujeto,
                    "fecha_creacion": datetime(2026, 12, 28, 15),
                    "vigente": True,
                }
                for sujeto in ("user_prueba", "user_retirado")
            ]
        elif "SELECT Fecha, Revision, Valor" in sql:
            resultado.mappings.return_value = [
                v
                for v in self.valores
                if params["desde"] <= v["Fecha"] <= params["hasta"]
            ]
        else:
            # Lo que la auditoría y la sesión consultan por su cuenta
            assert "SerieIndice" not in sql, f"Consulta inesperada: {sql}"
        return resultado


@pytest.fixture
def base() -> Base:
    return Base()


@pytest.fixture
def client(base: Base, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(series_api, "hoy", lambda: HOY)
    seguridad = MagicMock()
    seguridad.return_value.connect.return_value.__enter__.return_value.execute.return_value.mappings.return_value.all.return_value = []
    monkeypatch.setattr(mantenimiento, "motor", seguridad)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    app.dependency_overrides[cooperativa] = lambda: base.conn
    app.dependency_overrides[actual] = lambda: Actor(
        USUARIO.id_usuario,
        "org",
        "Ana Prueba",
        9,
        ("ADMIN",),
        frozenset(),
        (),
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def fallidos(monkeypatch: pytest.MonkeyPatch) -> list[audit.EventoAuditoria]:
    eventos: list[audit.EventoAuditoria] = []
    monkeypatch.setattr(audit, "registrar", eventos.append)
    return eventos


def test_cargar_tres_valores_en_una_serie_nueva(client: TestClient, base: Base) -> None:
    base.series.clear()

    alta = client.post(BASE, json=SERIE)
    carga = client.post(VALORES, json={"valores": list(reversed(TRES))})

    assert alta.status_code == 201
    assert alta.json() == SERIE | {"ultimaFecha": None, "ultimoValor": None}
    assert carga.status_code == 200
    assert carga.json() == {"registrados": 3, "corregidos": 0, "sinCambios": 0}
    assert base.altas == [
        {"fecha": "2026-10-01", "revision": 1, "valor": "7.1"},
        {"fecha": "2026-11-01", "revision": 1, "valor": "7.25"},
        {"fecha": "2026-12-01", "revision": 1, "valor": "7.4"},
    ]
    assert [
        (e["codigo"], e["tablaAfectada"], e["idObjetivo"]) for e in base.eventos
    ] == [
        ("PAR_VALOR_REGISTRADO", "Parametros.SerieIndice", "TASA_PASIVA"),
        ("PAR_VALOR_REGISTRADO", "Parametros.SerieIndiceValor", "TASA_PASIVA"),
    ]
    assert base.eventos[1]["cambios"]["despues"]["2026-12-01"] == "7.4"


def test_un_codigo_repetido_no_crea_otra_serie(
    client: TestClient, base: Base, fallidos: list[audit.EventoAuditoria]
) -> None:
    r = client.post(BASE, json=SERIE)

    assert (r.status_code, r.json()["code"]) == (409, "SERIE_DUPLICADA")
    assert base.eventos == []
    assert [e.resultado for e in fallidos] == ["Fallido"]


def test_otro_valor_para_la_misma_fecha_pide_confirmar_la_correccion(
    client: TestClient, base: Base, fallidos: list[audit.EventoAuditoria]
) -> None:
    base.registrar(date(2026, 12, 1), "7.30000000")
    base.registrar(date(2026, 12, 1), "7.35000000", revision=2)

    rechazada = client.post(VALORES, json={"valores": TRES})

    assert (rechazada.status_code, rechazada.json()["code"]) == (
        409,
        "VALOR_YA_REGISTRADO",
    )
    assert base.altas == []
    assert "motivo=VALOR_YA_REGISTRADO" in fallidos[0].descripcion

    corregida = client.post(VALORES, json={"valores": TRES, "corregir": True})

    assert corregida.json() == {"registrados": 2, "corregidos": 1, "sinCambios": 0}
    assert base.altas[-1] == {"fecha": "2026-12-01", "revision": 3, "valor": "7.4"}
    assert base.eventos[0]["cambios"]["antes"] == {"2026-12-01": "7.35000000"}


def test_repetir_una_carga_no_agrega_revisiones(client: TestClient, base: Base) -> None:
    for v in TRES:
        base.registrar(date.fromisoformat(str(v["fecha"])), str(v["valor"]))

    r = client.post(VALORES, json={"valores": TRES})

    assert r.json() == {"registrados": 0, "corregidos": 0, "sinCambios": 3}
    assert (base.altas, base.eventos) == ([], [])


@pytest.mark.parametrize(
    ("unidad", "valores", "codigo"),
    [
        ("PORCENTAJE", [TRES[0], TRES[0]], "FECHA_REPETIDA"),
        ("PORCENTAJE", [{"fecha": "2026-12-29", "valor": 7}], "FECHA_FUERA_DE_RANGO"),
        ("PORCENTAJE", [{"fecha": "1899-12-31", "valor": 7}], "FECHA_FUERA_DE_RANGO"),
        ("INDICE", [{"fecha": "2026-12-01", "valor": 0}], "INDICE_NO_POSITIVO"),
    ],
)
def test_una_carga_incoherente_no_registra_nada(
    client: TestClient, base: Base, unidad: str, valores: list[Any], codigo: str
) -> None:
    base.unidad = unidad

    r = client.post(VALORES, json={"valores": valores})

    assert (r.status_code, r.json()["code"]) == (422, codigo)
    assert (base.altas, base.eventos) == ([], [])


def test_una_tasa_puede_ser_negativa_y_la_fecha_puede_ser_hoy(
    client: TestClient, base: Base
) -> None:
    r = client.post(
        VALORES, json={"valores": [{"fecha": HOY.isoformat(), "valor": "-0.12345678"}]}
    )

    assert r.status_code == 200
    assert base.altas[0]["valor"] == "-0.12345678"


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"valores": []},
        {"valores": [{"fecha": "2026-12-01", "valor": "7,4"}]},
        {"valores": [{"fecha": "2026-12-01", "valor": "0.123456789"}]},
        {"valores": [{"fecha": "2026-12-01", "valor": 7, "revision": 9}]},
        {
            "valores": [
                {"fecha": date.fromordinal(730_000 + i).isoformat(), "valor": 1}
                for i in range(series.MAX_VALORES + 1)
            ]
        },
    ],
)
def test_la_carga_valida_forma_y_tope(
    client: TestClient, base: Base, cuerpo: dict[str, Any]
) -> None:
    assert client.post(VALORES, json=cuerpo).status_code == 400
    assert base.altas == []


@pytest.mark.parametrize(
    "cambio",
    [
        {"codigo": "tasa pasiva"},
        {"nombre": "   "},
        {"unidad": "DOLARES"},
        {"periodicidad": "QUINCENAL"},
        {"idEntidad": 42},
    ],
)
def test_el_alta_valida_la_definicion(
    client: TestClient, base: Base, cambio: dict[str, Any]
) -> None:
    base.series.clear()

    assert client.post(BASE, json=SERIE | cambio).status_code == 400
    assert base.series == set()


def test_consultar_series_y_valores(client: TestClient, base: Base) -> None:
    lista = client.get(BASE)
    pagina = client.get(
        VALORES,
        params={"desde": "2026-01-01", "historial": "true", "page": 2, "pageSize": 10},
    )

    assert lista.json() == [SERIE | {"ultimaFecha": "2026-12-28", "ultimoValor": 7.4}]
    cuerpo = pagina.json()
    assert (cuerpo["total"], cuerpo["page"], cuerpo["pageSize"]) == (3, 2, 10)
    assert cuerpo["items"][0] == {
        "fecha": "2026-12-01",
        "valor": 7.4,
        "revision": 2,
        "vigente": True,
        "responsable": "Ana Prueba(9)",
        "fechaCreacion": "2026-12-28T15:00:00Z",
    }
    assert cuerpo["items"][1]["responsable"] == "Usuario institucional"
    filtro = next(p for sql, p in base.consultas if "OFFSET" in sql)
    assert (filtro["historial"], filtro["salto"], filtro["hasta"]) == (1, 10, date.max)


def test_la_consulta_rechaza_rango_invertido_y_serie_ajena(client: TestClient) -> None:
    invertido = client.get(
        VALORES, params={"desde": "2026-12-01", "hasta": "2026-11-01"}
    )
    ajena = client.get(f"{BASE}/OTRA/valores")

    assert (invertido.status_code, invertido.json()["code"]) == (422, "RANGO_INVALIDO")
    assert (ajena.status_code, ajena.json()["code"]) == (404, "SERIE_NO_ENCONTRADA")


def test_sin_la_migracion_no_hay_series_ni_error_interno(
    client: TestClient, base: Base
) -> None:
    base.instalada = False

    assert client.get(BASE).json() == []
    for r in (
        client.get(VALORES),
        client.post(BASE, json=SERIE),
        client.post(VALORES, json={"valores": TRES}),
    ):
        assert (r.status_code, r.json()["code"]) == (503, "SERIES_NO_DISPONIBLES")


@pytest.mark.parametrize("rol", ["SUPERVISOR", "ASESOR"])
def test_solo_admin_escribe(client: TestClient, base: Base, rol: str) -> None:
    simular_sesion(app, usuario_con_roles(rol))

    assert client.get(BASE).status_code == 200
    assert client.post(BASE, json=SERIE).status_code == 403
    assert client.post(VALORES, json={"valores": TRES}).status_code == 403
    assert base.altas == []


def test_un_cajero_no_consulta(client: TestClient) -> None:
    simular_sesion(app, usuario_con_roles("CAJERO"))

    assert client.get(BASE).status_code == 403
    assert client.get(VALORES).status_code == 403


def test_solo_se_escribe_desde_la_matriz(
    client: TestClient, base: Base, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.auth import agencias

    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _: False)

    r = client.post(VALORES, json={"valores": TRES})

    assert (r.status_code, r.json()["code"]) == (403, "ACCESO_EXCLUSIVO_MATRIZ")
    assert base.altas == []
