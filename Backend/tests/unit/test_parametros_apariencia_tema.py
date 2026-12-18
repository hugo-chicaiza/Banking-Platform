"""Pruebas unitarias para el color institucional personalizable (APARIENCIA_COLOR_TEMA)."""

from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.migraciones import archivos
from app.core.security import secciones
from app.core.security.auth import ROLES
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.parametros import apariencia, general, mantenimiento, service
from app.modules.parametros.tipos import convertir
from app.modules.seguridad import funciones
from app.modules.seguridad.schemas import AccesosEfectivos
from tests.sesion import simular_sesion, usuario_con_roles

HOY = date(2026, 12, 18)


class _Result:
    def __init__(self, rows: list[dict] | None = None, scalar_val=None):
        self._rows = rows or []
        self._scalar = scalar_val

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        if not self._rows:
            return None
        return SimpleNamespace(**self._rows[0])

    def scalar(self):
        return self._scalar

    def scalar_one(self):
        if self._scalar is None:
            raise AssertionError("Se esperaba un escalar.")
        return self._scalar

    def __iter__(self):
        return iter(self._rows)


class _MappingsResult(_Result):
    def first(self):  # type: ignore[override]
        return self._rows[0] if self._rows else None


class FakeParametrosConn:
    """Conexión simulada en memoria para Parametros.Parametro y Parametros.ParametroValor."""

    def __init__(self, *, con_parametro: bool = True, con_valor_inicial: bool = True):
        self.parametros: list[dict] = []
        self.valores: list[dict] = []
        self._next_id = 1
        self.commits = 0
        self.rollbacks = 0
        if con_parametro:
            self.parametros.append(
                {
                    "IdParametro": 1,
                    "Clave": apariencia.CLAVE,
                    "Modulo": "Apariencia",
                    "Descripcion": "Color institucional principal",
                    "TipoDato": "Texto",
                    "Unidad": None,
                    "ValorMinimo": None,
                    "ValorMaximo": None,
                    "ValoresPermitidos": None,
                    "EsSensible": False,
                    "AdmiteAgencia": False,
                    "Estado": "A",
                }
            )
            if con_valor_inicial:
                self.valores.append(
                    {
                        "IdParametroValor": self._next_id,
                        "IdParametro": 1,
                        "IdAgencia": None,
                        "Valor": apariencia.COLOR_DEFECTO,
                        "VigenciaDesde": date(2026, 1, 1),
                        "VigenciaHasta": None,
                        "Estado": "A",
                        "IdSolicitud": None,
                        "CreadoPor": None,
                        "FechaCreacion": datetime(2026, 1, 1, 0, 0),
                        "IdValorAnterior": None,
                        "VigenciaHastaAnterior": None,
                    }
                )
                self._next_id += 1

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        params = params or {}
        if "FROM Parametros.Parametro" in sql and "WHERE Clave" in sql:
            clave = params.get("clave")
            filas = [p for p in self.parametros if p["Clave"] == clave]
            return _MappingsResult(filas, filas[0]["IdParametro"] if filas else None)
        if "SELECT TOP(1) IdParametroValor,Valor FROM Parametros.ParametroValor" in sql:
            id_p = params["id"]
            fecha = params["fecha"]
            agencia = params.get("agencia")
            candidatos = [
                v
                for v in self.valores
                if v["IdParametro"] == id_p
                and v["Estado"] == "A"
                and v["VigenciaDesde"] <= fecha
                and (v["VigenciaHasta"] is None or v["VigenciaHasta"] >= fecha)
                and (v["IdAgencia"] == agencia or v["IdAgencia"] is None)
            ]
            candidatos.sort(
                key=lambda v: (v["IdAgencia"] is not None, v["VigenciaDesde"]),
                reverse=True,
            )
            if not candidatos:
                return _Result([])
            top = candidatos[0]
            return _Result(
                [{"IdParametroValor": top["IdParametroValor"], "Valor": top["Valor"]}]
            )
        if "SELECT * FROM Parametros.ParametroValor WHERE IdParametro=" in sql:
            id_p = params["id"]
            agencia = params.get("agencia")
            filas = [
                dict(v)
                for v in self.valores
                if v["IdParametro"] == id_p
                and (v["IdAgencia"] == agencia or v["IdAgencia"] is None)
            ]
            filas.sort(
                key=lambda v: (v["VigenciaDesde"], v["IdParametroValor"]), reverse=True
            )
            return _MappingsResult(filas)
        if "AND VigenciaDesde > :desde" in sql:
            id_p = params["id"]
            desde = params["desde"]
            existe = any(
                v["IdParametro"] == id_p
                and v["IdAgencia"] is None
                and v["Estado"] == "A"
                and v["VigenciaDesde"] > desde
                for v in self.valores
            )
            return _Result(scalar_val=1 if existe else None)
        if "AND VigenciaDesde = :desde" in sql:
            id_p = params["id"]
            desde = params["desde"]
            filas = [
                {
                    "IdParametroValor": v["IdParametroValor"],
                    "IdValorAnterior": v["IdValorAnterior"],
                    "VigenciaHastaAnterior": v["VigenciaHastaAnterior"],
                }
                for v in self.valores
                if v["IdParametro"] == id_p
                and v["IdAgencia"] is None
                and v["Estado"] == "A"
                and v["VigenciaDesde"] == desde
            ]
            return _MappingsResult(filas)
        if "UPDATE Parametros.ParametroValor SET Estado = 'C'" in sql:
            for v in self.valores:
                if v["IdParametroValor"] == params["id"] and v["Estado"] == "A":
                    v["Estado"] = "C"
            return _Result()
        if "UPDATE Parametros.ParametroValor SET VigenciaHasta = :hasta" in sql:
            for v in self.valores:
                if v["IdParametroValor"] == params["id"] and v["Estado"] == "A":
                    v["VigenciaHasta"] = params["hasta"]
            return _Result()
        if "AND VigenciaDesde>=:desde" in sql:
            id_p = params["id"]
            agencia = params.get("agencia")
            desde = params["desde"]
            existe = any(
                v["IdParametro"] == id_p
                and v["IdAgencia"] == agencia
                and v["Estado"] == "A"
                and v["VigenciaDesde"] >= desde
                for v in self.valores
            )
            return _Result(scalar_val=1 if existe else None)
        if "SELECT TOP(1) * FROM Parametros.ParametroValor WHERE IdParametro=" in sql:
            id_p = params["id"]
            agencia = params.get("agencia")
            desde = params["desde"]
            filas = [
                dict(v)
                for v in self.valores
                if v["IdParametro"] == id_p
                and v["IdAgencia"] == agencia
                and v["Estado"] == "A"
                and v["VigenciaDesde"] < desde
                and (v["VigenciaHasta"] is None or v["VigenciaHasta"] >= desde)
            ]
            filas.sort(key=lambda v: v["VigenciaDesde"], reverse=True)
            return _MappingsResult(filas)
        if "UPDATE Parametros.ParametroValor SET VigenciaHasta=" in sql:
            for v in self.valores:
                if v["IdParametroValor"] == params["id"]:
                    v["VigenciaHasta"] = params["hasta"]
            return _Result()
        if "SELECT 1 FROM Parametros.ParametroValor WHERE IdParametro=" in sql:
            id_p = params["id"]
            agencia = params.get("agencia")
            desde = params["desde"]
            hasta = params.get("hasta") or date(9999, 12, 31)
            solape = any(
                v["IdParametro"] == id_p
                and v["IdAgencia"] == agencia
                and v["Estado"] == "A"
                and v["VigenciaDesde"] <= hasta
                and desde <= (v["VigenciaHasta"] or date(9999, 12, 31))
                for v in self.valores
            )
            return _Result(scalar_val=1 if solape else None)
        if "INSERT Parametros.ParametroValor" in sql:
            self.valores.append(
                {
                    "IdParametroValor": self._next_id,
                    "IdParametro": params["id"],
                    "IdAgencia": params.get("agencia"),
                    "Valor": params["valor"],
                    "VigenciaDesde": params["desde"],
                    "VigenciaHasta": params.get("hasta"),
                    "Estado": "A",
                    "IdSolicitud": params.get("solicitud"),
                    "CreadoPor": params.get("actor"),
                    "FechaCreacion": datetime(2026, 12, 18, 12, 0),
                    "IdValorAnterior": None,
                    "VigenciaHastaAnterior": None,
                }
            )
            self._next_id += 1
            return _Result()
        if "SELECT IdParametroValor FROM Parametros.ParametroValor" in sql:
            for v in self.valores:
                if (
                    v["IdParametro"] == params["id"]
                    and v["IdAgencia"] == params.get("agencia")
                    and v["VigenciaDesde"] == params["desde"]
                    and v["Estado"] == "A"
                ):
                    return _Result(scalar_val=v["IdParametroValor"])
            return _Result(scalar_val=None)
        if "UPDATE Parametros.ParametroValor SET IdValorAnterior=" in sql:
            for v in self.valores:
                if v["IdParametroValor"] == params["id"]:
                    v["IdValorAnterior"] = params["anterior"]
                    v["VigenciaHastaAnterior"] = params["hasta"]
            return _Result()
        raise AssertionError(f"Consulta inesperada en FakeParametrosConn: {sql}")


@pytest.mark.parametrize(
    "color",
    ["#660C6B", "#000000", "#ffffff", "#FF8F00", "#1a2B3c"],
)
def test_acepta_colores_hex_validos(color):
    assert convertir({"TipoDato": "Texto", "Clave": apariencia.CLAVE}, color) == color


@pytest.mark.parametrize(
    "color",
    [
        "",
        "660C6B",
        "#660",
        "#660C6BFF",
        "#660C6G",
        " #660C6B",
        "#660C6B ",
        "rgb(102,12,107)",
        "morado",
    ],
)
def test_rechaza_colores_hex_invalidos(color):
    with pytest.raises(HTTPException) as exc:
        convertir({"TipoDato": "Texto", "Clave": apariencia.CLAVE}, color)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "TIPO_PARAMETRO_INVALIDO"  # type: ignore[index]


def test_color_vigente_usa_morado_por_defecto_si_falta_parametro():
    conn = cast(
        Connection, FakeParametrosConn(con_parametro=False, con_valor_inicial=False)
    )
    assert apariencia.color_vigente(conn, HOY) == ("#660C6B", "DEFECTO")

    conn_sin_valor = cast(
        Connection, FakeParametrosConn(con_parametro=True, con_valor_inicial=False)
    )
    assert apariencia.color_vigente(conn_sin_valor, HOY) == ("#660C6B", "DEFECTO")


def test_color_vigente_propaga_error_no_404(monkeypatch):
    def fallo(*_args):
        raise HTTPException(status_code=503, detail={"code": "BD_CAIDA"})

    monkeypatch.setattr(general, "valor", fallo)
    with pytest.raises(HTTPException) as exc:
        apariencia.color_vigente(cast(Connection, FakeParametrosConn()), HOY)
    assert exc.value.status_code == 503


@pytest.fixture
def entorno(monkeypatch):
    conn = FakeParametrosConn()
    actor = Actor(
        sujeto="user_admin_tema",
        organizacion="org_test",
        nombre="Admin Tema",
        id_interno=1,
        roles=("ADMIN",),
        permisos=frozenset(),
        agencias=("001",),
    )
    monkeypatch.setattr(service, "hoy", lambda: HOY)
    monkeypatch.setattr(mantenimiento, "hoy", lambda: HOY)
    monkeypatch.setattr(mantenimiento, "nombres", lambda *_args: {None: "Sistema"})
    monkeypatch.setattr(mantenimiento, "encolar", lambda *_args, **_kwargs: None)
    app.dependency_overrides[cooperativa] = lambda: conn
    app.dependency_overrides[aprobaciones.actual] = lambda: actor
    with TestClient(app) as client:
        yield client, conn, actor
    app.dependency_overrides.clear()


def test_get_tema_requiere_autenticacion(entorno):
    client, _, _ = entorno
    r = client.get("/api/v1/parametros/tema")
    assert r.status_code == 401


@pytest.mark.parametrize("rol", ROLES)
def test_cualquier_usuario_autenticado_puede_leer_el_tema(entorno, monkeypatch, rol):
    client, _, _ = entorno
    monkeypatch.setattr(
        secciones, "get_settings", lambda: SimpleNamespace(editor_accesos_activo=True)
    )
    monkeypatch.setattr(
        secciones,
        "efectivos",
        lambda _u: AccesosEfectivos(version="v1", habilitadas=[]),
    )
    monkeypatch.setattr(funciones, "activa", lambda: False)
    simular_sesion(app, usuario_con_roles(rol))

    r = client.get("/api/v1/parametros/tema")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.json() == {"colorTema": "#660C6B", "origen": "PARAMETRO"}


def test_get_tema_funciona_con_modelo_funciones_activo(entorno, monkeypatch):
    client, _, _ = entorno
    monkeypatch.setattr(funciones, "activa", lambda: True)
    monkeypatch.setattr(
        funciones,
        "efectivos",
        lambda _u: SimpleNamespace(funciones=[], rutas=[]),
    )
    simular_sesion(app, usuario_con_roles("CAJERO"))

    r = client.get("/api/v1/parametros/tema")
    assert r.status_code == 200
    assert r.json() == {"colorTema": "#660C6B", "origen": "PARAMETRO"}


def test_solo_admin_puede_cambiar_color_sin_aprobacion_y_global(entorno, monkeypatch):
    client, conn, actor = entorno
    monkeypatch.setattr(
        secciones, "get_settings", lambda: SimpleNamespace(editor_accesos_activo=False)
    )
    monkeypatch.setattr(funciones, "activa", lambda: False)

    # Un SUPERVISOR no puede editar el parametro
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    app.dependency_overrides[aprobaciones.actual] = lambda: replace(
        actor, roles=("SUPERVISOR",)
    )
    r_prohibido = client.post(
        "/api/v1/parametros/APARIENCIA_COLOR_TEMA/valores",
        json={"valor": "#1E88E5", "vigenciaDesde": HOY.isoformat()},
    )
    assert r_prohibido.status_code == 403
    assert r_prohibido.json()["code"] == "SIN_PERMISO"

    # ADMIN si puede, sin segunda persona (201, no 202)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    app.dependency_overrides[aprobaciones.actual] = lambda: actor

    # Rechaza alcance por agencia
    r_agencia = client.post(
        "/api/v1/parametros/APARIENCIA_COLOR_TEMA/valores",
        json={
            "valor": "#1E88E5",
            "vigenciaDesde": HOY.isoformat(),
            "idAgencia": "001",
        },
    )
    assert r_agencia.status_code == 422
    assert r_agencia.json()["code"] == "ALCANCE_NO_ADMITIDO"

    # Rechaza formato hex invalido
    r_hex = client.post(
        "/api/v1/parametros/APARIENCIA_COLOR_TEMA/valores",
        json={"valor": "#fff", "vigenciaDesde": HOY.isoformat()},
    )
    assert r_hex.status_code == 422
    assert r_hex.json()["code"] == "TIPO_PARAMETRO_INVALIDO"

    # Primer cambio hoy: 201 inmediato
    r_ok = client.post(
        "/api/v1/parametros/APARIENCIA_COLOR_TEMA/valores",
        json={"valor": "#1E88E5", "vigenciaDesde": HOY.isoformat()},
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["estado"] == "Registrado"

    # Segundo cambio el mismo dia: tambien funciona y actualiza el color vigente
    r_ok2 = client.post(
        "/api/v1/parametros/APARIENCIA_COLOR_TEMA/valores",
        json={"valor": "#2E7D32", "vigenciaDesde": HOY.isoformat()},
    )
    assert r_ok2.status_code == 201

    # Un cajero lee inmediatamente el nuevo color
    simular_sesion(app, usuario_con_roles("CAJERO"))
    r_cajero = client.get("/api/v1/parametros/tema")
    assert r_cajero.status_code == 200
    assert r_cajero.json() == {"colorTema": "#2E7D32", "origen": "PARAMETRO"}
    assert conn.commits >= 2


def test_migracion_apariencia_cumple_convencion_y_semilla():
    raiz = Path(__file__).parents[2]
    migraciones = archivos.descubrir(raiz / "migrations/cooperativa")
    nombres = [m.archivo for m in migraciones]
    assert "202612181300_parametros_apariencia_color_tema.up.sql" in nombres
    sql = (
        raiz
        / "migrations/cooperativa/202612181300_parametros_apariencia_color_tema.up.sql"
    ).read_text(encoding="utf-8")
    assert "APARIENCIA_COLOR_TEMA" in sql
    assert "#660C6B" in sql
    assert "'Texto',0,0" in sql
