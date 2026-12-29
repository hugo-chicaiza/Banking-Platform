"""Series de tasas e índices: alta, carga, corrección e historial (PAR-I03, #867), y las
oficiales, comunes a todas las cooperativas (#865).

Sin BD: la conexión responde a las consultas del módulo con las tablas en memoria. Las
consultas reales se prueban en tests/integration/test_par_i03_migracion_sql.py.
"""

import json
from collections.abc import Iterator
from dataclasses import fields
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.database import entidad
from app.core.database.db import cooperativa
from app.core.security import audit
from app.main import app
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.router import actual
from app.modules.parametros import comunes, mantenimiento, series, series_api
from app.modules.parametros.series_sql import OFICIALES, PROPIAS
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
PROPIA = SERIE | {"oficial": False}
OFICIAL = SERIE | {"codigo": "IPC", "nombre": "Índice de precios", "oficial": True}
TRES = [
    {"fecha": "2026-10-01", "valor": 7.1},
    {"fecha": "2026-11-01", "valor": 7.25},
    {"fecha": "2026-12-01", "valor": 7.4},
]


class Base:
    def __init__(self) -> None:
        self.instalada = True
        self.con_oficiales = True
        self.unidad = "PORCENTAJE"
        self.series = {"TASA_PASIVA"}
        self.oficiales: set[str] = set()
        # Las series de otras cooperativas, por entidad
        self.ajenas: dict[int, set[str]] = {}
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

    def _de(self, sql: str) -> set[str]:
        """Los códigos que esa consulta ve: los oficiales o los de la entidad en curso."""
        if "SerieOficial" in sql:
            return self.oficiales
        return self.ajenas.get(entidad.id_actual(), self.series)

    def _ejecutar(self, consulta: Any, params: dict[str, Any] | None = None) -> Any:
        sql, params, resultado = str(consulta), params or {}, MagicMock()
        self.consultas.append((sql, params))
        if "OBJECT_ID" in sql:
            hay = self.con_oficiales if "SerieOficial" in sql else self.instalada
            resultado.scalar.return_value = 1 if hay else None
        elif "INSERT Auditoria.EventoPendiente" in sql:
            self.eventos.append(json.loads(params["contenido"]))
        elif "INSERT Parametros.Serie" in sql and "OPENJSON" in sql:
            self.altas += json.loads(params["filas"])
        elif "INSERT Parametros.Serie" in sql:
            if params["codigo"] in self._de(sql):
                raise IntegrityError("", {}, Exception("(2627) UQ_Serie_Codigo"))
            self._de(sql).add(params["codigo"])
        elif "OUTER APPLY" in sql:
            ultimo = {"ultima_fecha": HOY, "ultimo_valor": Decimal("7.40000000")}
            definida = OFICIAL if "SerieOficial" in sql else SERIE
            resultado.mappings.return_value = [
                {k: v for k, v in definida.items() if k != "oficial"} | ultimo
                for _ in self._de(sql)
            ]
        elif "WHERE Codigo = :codigo" in sql:
            fila = (
                {"id_serie": 5, "unidad": self.unidad}
                if params["codigo"] in self._de(sql)
                else None
            )
            resultado.first.return_value = fila
            resultado.mappings.return_value.first.return_value = fila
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
            assert "Parametros.Serie" not in sql, f"Consulta inesperada: {sql}"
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
    assert alta.json() == PROPIA | {"ultimaFecha": None, "ultimoValor": None}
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

    assert lista.json() == [PROPIA | {"ultimaFecha": "2026-12-28", "ultimoValor": 7.4}]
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


# --- Series oficiales, comunes a todas las cooperativas -----------------------------------


@pytest.fixture
def plataforma(monkeypatch: pytest.MonkeyPatch) -> list[int | None]:
    """Quien escribe es administrador de plataforma; anota a quién se le exigió."""
    exigidos: list[int | None] = []
    monkeypatch.setattr(series, "exigir_administrador_plataforma", exigidos.append)
    return exigidos


@pytest.fixture
def tres_cooperativas(monkeypatch: pytest.MonkeyPatch) -> None:
    todas = [entidad.Entidad(i, f"org_{i}") for i in (entidad.id_actual(), 41, 42)]
    monkeypatch.setattr(entidad, "_leer_registro", lambda: todas)
    monkeypatch.setattr(comunes, "_nombre", lambda id_: f"Cooperativa {id_}")


def test_las_consultas_oficiales_son_las_propias_con_otra_tabla() -> None:
    for campo in fields(PROPIAS):
        propia = str(getattr(PROPIAS, campo.name))
        esperada = propia.replace("v.IdEntidad = s.IdEntidad AND ", "")
        esperada = esperada.replace("SerieIndice", "SerieOficial")
        assert str(getattr(OFICIALES, campo.name)) == esperada


@pytest.mark.usefixtures("tres_cooperativas")
def test_crear_y_cargar_una_oficial(
    client: TestClient, base: Base, plataforma: list[int | None]
) -> None:
    alta = client.post(BASE, json=OFICIAL)
    carga = client.post(f"{BASE}/IPC/valores", json={"valores": TRES})

    assert (alta.status_code, alta.json()["oficial"]) == (201, True)
    assert carga.json() == {"registrados": 3, "corregidos": 0, "sinCambios": 0}
    assert (base.oficiales, base.series) == ({"IPC"}, {"TASA_PASIVA"})
    assert plataforma == [USUARIO.id_interno] * 2
    assert [e["tablaAfectada"] for e in base.eventos] == [
        "Parametros.SerieOficial",
        "Parametros.SerieOficialValor",
    ]
    # La conexión pasa por las tres y vuelve a la suya
    propia = entidad.id_actual()
    fijadas = [a.args[1][0] for a in base.conn.exec_driver_sql.call_args_list]
    assert fijadas == [*sorted((propia, 41, 42)), propia]


def test_las_oficiales_y_las_propias_salen_juntas(
    client: TestClient, base: Base
) -> None:
    base.oficiales.add("IPC")

    lista = client.get(BASE).json()
    pagina = client.get(f"{BASE}/IPC/valores")

    assert [(s["codigo"], s["oficial"]) for s in lista] == [
        ("IPC", True),
        ("TASA_PASIVA", False),
    ]
    assert pagina.json()["total"] == 3


def test_solo_plataforma_escribe_una_oficial(
    client: TestClient,
    base: Base,
    fallidos: list[audit.EventoAuditoria],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def negar(_: int | None) -> None:
        raise problema(403, "SIN_PERMISO", "Exige un administrador de plataforma.")

    monkeypatch.setattr(series, "exigir_administrador_plataforma", negar)
    base.oficiales.add("IPC")

    alta = client.post(BASE, json=OFICIAL | {"codigo": "TPR"})
    carga = client.post(f"{BASE}/IPC/valores", json={"valores": TRES})
    propia = client.post(VALORES, json={"valores": TRES})

    assert [r.status_code for r in (alta, carga, propia)] == [403, 403, 200]
    assert (base.oficiales, len(base.altas)) == ({"IPC"}, 3)
    rechazos = [e for e in fallidos if e.accion == "PAR_VALOR_REGISTRADO"]
    assert ["motivo=SIN_PERMISO" in e.descripcion for e in rechazos] == [True, True]


@pytest.mark.usefixtures("plataforma", "tres_cooperativas")
@pytest.mark.parametrize(
    ("ajenas", "propias", "codigo", "mensaje"),
    [
        (
            {42: {"IPC"}},
            set(),
            "OTRA_COOPERATIVA_LO_IMPIDE",
            "Cooperativa 42: Ya hay una serie con ese código.",
        ),
        # Si también es suya, el mensaje no manda a mirar otra
        (
            {41: {"IPC"}},
            {"IPC"},
            "SERIE_DUPLICADA",
            "Ya hay una serie con ese código.",
        ),
    ],
)
def test_una_oficial_no_repite_el_codigo_de_ninguna_cooperativa(
    client: TestClient,
    base: Base,
    ajenas: dict[int, set[str]],
    propias: set[str],
    codigo: str,
    mensaje: str,
) -> None:
    base.ajenas, base.series = {41: set(), 42: set()} | ajenas, propias

    r = client.post(BASE, json=OFICIAL)

    assert (r.status_code, r.json()["code"]) == (409, codigo)
    assert r.json()["detail"] == mensaje
    assert base.eventos == []


def test_una_propia_no_repite_el_codigo_de_una_oficial(
    client: TestClient, base: Base
) -> None:
    base.oficiales.add("IPC")

    r = client.post(BASE, json=OFICIAL | {"oficial": False})

    assert (r.status_code, r.json()["code"]) == (409, "SERIE_DUPLICADA")
    assert base.series == {"TASA_PASIVA"}


@pytest.mark.usefixtures("plataforma")
def test_sin_su_migracion_no_hay_oficiales_y_las_propias_siguen(
    client: TestClient, base: Base
) -> None:
    base.con_oficiales = False

    r = client.post(BASE, json=OFICIAL)

    assert (r.status_code, r.json()["code"]) == (503, "SERIES_NO_DISPONIBLES")
    assert client.post(VALORES, json={"valores": TRES}).status_code == 200
    assert [s["codigo"] for s in client.get(BASE).json()] == ["TASA_PASIVA"]


@pytest.mark.usefixtures("plataforma")
def test_sin_el_registro_de_cooperativas_no_se_crea_una_oficial(
    client: TestClient, base: Base, monkeypatch: pytest.MonkeyPatch
) -> None:
    sin_registro = MagicMock(side_effect=entidad.RegistroNoDisponible)
    monkeypatch.setattr(entidad, "recorrer_en_transaccion", sin_registro)

    r = client.post(BASE, json=OFICIAL)

    assert (r.status_code, r.json()["code"]) == (503, "COOPERATIVAS_NO_DISPONIBLES")
    assert base.eventos == []
