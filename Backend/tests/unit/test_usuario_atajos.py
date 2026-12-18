"""Pruebas unitarias para los atajos personalizados de inicio por usuario."""

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.database.db import seguridad
from app.core.migraciones import archivos
from app.core.security.auth import ROLES
from app.main import app
from app.modules.auth import atajos
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles


class _ScalarsResult:
    def __init__(self, values: list):
        self._values = values

    def __iter__(self):
        return iter(self._values)


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class FakeAtajosConn:
    """Simulación en memoria de Organizacion.Usuarios y Organizacion.UsuarioAtajoInicio."""

    def __init__(self, *, usuarios_activos: set[int] | None = None):
        self.usuarios_activos = (
            set(usuarios_activos) if usuarios_activos is not None else {1, 2}
        )
        self.filas: list[tuple[int, str, int]] = []
        self._pendientes: list[tuple[int, str, int]] | None = None
        self.fallar_commit = False
        self.commits = 0
        self.rollbacks = 0

    def _trabajo(self) -> list[tuple[int, str, int]]:
        if self._pendientes is None:
            self._pendientes = list(self.filas)
        return self._pendientes

    def commit(self):
        if self.fallar_commit:
            raise OperationalError("COMMIT", {}, Exception("sin conexion"))
        if self._pendientes is not None:
            self.filas = self._pendientes
            self._pendientes = None
        self.commits += 1

    def rollback(self):
        self._pendientes = None
        self.rollbacks += 1

    def scalars(self, stmt, params: dict | None = None):
        sql = " ".join(str(stmt).split())
        assert "FROM Organizacion.UsuarioAtajoInicio" in sql
        params = params or {}
        uid = params["id"]
        propias = sorted((orden, clave) for u, clave, orden in self.filas if u == uid)
        return _ScalarsResult([clave for _, clave in propias])

    def execute(self, stmt, params: dict | list[dict] | None = None):
        sql = " ".join(str(stmt).split())
        if "FROM Organizacion.Usuarios" in sql:
            params = params or {}
            assert isinstance(params, dict)
            uid = params["id"]
            return _ScalarResult(uid if uid in self.usuarios_activos else None)
        if "DELETE FROM Organizacion.UsuarioAtajoInicio" in sql:
            params = params or {}
            assert isinstance(params, dict)
            uid = params["id"]
            trabajo = self._trabajo()
            self._pendientes = [f for f in trabajo if f[0] != uid]
            return _ScalarResult(None)
        if "INSERT INTO Organizacion.UsuarioAtajoInicio" in sql:
            trabajo = self._trabajo()
            items = params if isinstance(params, list) else [params or {}]
            for item in items:
                trabajo.append((item["id"], item["clave"], item["orden"]))
            return _ScalarResult(None)
        raise AssertionError(f"Consulta inesperada: {sql}")


@pytest.fixture
def entorno():
    conn = FakeAtajosConn(usuarios_activos={1, 2})
    app.dependency_overrides[seguridad] = lambda: conn
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, conn
    app.dependency_overrides.clear()


def test_atajos_exigen_autenticacion_y_vinculo_activo(entorno):
    client, _ = entorno
    assert client.get("/api/v1/auth/atajos").status_code == 401
    assert client.put("/api/v1/auth/atajos", json={"atajos": []}).status_code == 401

    simular_sesion(app, replace(USUARIO, id_interno=None))
    assert client.get("/api/v1/auth/atajos").status_code == 403
    assert client.put("/api/v1/auth/atajos", json={"atajos": []}).status_code == 403


@pytest.mark.parametrize("rol", ROLES)
def test_cualquier_rol_autenticado_lee_y_guarda_sus_atajos(entorno, rol):
    client, conn = entorno
    usuario = replace(usuario_con_roles(rol), id_interno=1)
    simular_sesion(app, usuario)

    r_inicial = client.get("/api/v1/auth/atajos")
    assert r_inicial.status_code == 200
    assert r_inicial.headers["cache-control"] == "no-store"
    assert r_inicial.json() == {"atajos": [], "maximo": atajos.MAX_ATAJOS}

    claves = ["registrar-cliente", "abrir_cuenta", "caja-deposito-1"]
    r_put = client.put("/api/v1/auth/atajos", json={"atajos": claves})
    assert r_put.status_code == 200
    assert r_put.json() == {"atajos": claves, "maximo": atajos.MAX_ATAJOS}

    # Idempotente y preserva orden exacto
    claves_reordenadas = ["caja-deposito-1", "registrar-cliente"]
    r_put2 = client.put("/api/v1/auth/atajos", json={"atajos": claves_reordenadas})
    assert r_put2.status_code == 200
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == claves_reordenadas
    assert conn.commits >= 2


def test_aislamiento_entre_usuarios_y_limpieza(entorno):
    client, _ = entorno
    simular_sesion(app, replace(usuario_con_roles("CAJERO"), id_interno=1))
    assert (
        client.put(
            "/api/v1/auth/atajos", json={"atajos": ["caja-deposito", "caja-retiro"]}
        ).status_code
        == 200
    )

    simular_sesion(app, replace(usuario_con_roles("ASESOR"), id_interno=2))
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == []
    assert (
        client.put(
            "/api/v1/auth/atajos", json={"atajos": ["registrar-cliente"]}
        ).status_code
        == 200
    )

    # Limpiar usuario 2 no afecta al usuario 1
    assert client.put("/api/v1/auth/atajos", json={"atajos": []}).status_code == 200
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == []

    simular_sesion(app, replace(usuario_con_roles("CAJERO"), id_interno=1))
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == [
        "caja-deposito",
        "caja-retiro",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"atajos": [f"accion-{i}" for i in range(13)]},  # supera maximo 12
        {"atajos": ["registrar-cliente", "registrar-cliente"]},  # duplicados
        {"atajos": [""]},  # vacio
        {"atajos": ["RegistrarCliente"]},  # mayusculas
        {"atajos": ["registrar cliente"]},  # espacios
        {"atajos": ["registrar/cliente"]},  # barra
        {"atajos": ["a" * 41]},  # >40 caracteres
        {"atajos": ["registrar-cliente"], "extra": True},  # campo desconocido
    ],
)
def test_put_atajos_rechaza_entradas_invalidas(entorno, payload):
    client, _ = entorno
    simular_sesion(app, replace(USUARIO, id_interno=1))
    r = client.put("/api/v1/auth/atajos", json=payload)
    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


def test_put_atajos_acepta_maximo_12_y_revierte_si_falla_commit(entorno):
    client, conn = entorno
    simular_sesion(app, replace(USUARIO, id_interno=1))
    doce = [f"accion_{i}" for i in range(12)]
    assert client.put("/api/v1/auth/atajos", json={"atajos": doce}).status_code == 200
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == doce

    conn.fallar_commit = True
    r_error = client.put("/api/v1/auth/atajos", json={"atajos": ["otra"]})
    assert r_error.status_code == 500
    assert r_error.json()["code"] == "ERROR_INTERNO"
    assert conn.rollbacks >= 1
    assert client.get("/api/v1/auth/atajos").json()["atajos"] == doce


def test_migracion_atajos_cumple_convencion():
    raiz = Path(__file__).parents[2]
    migraciones = archivos.descubrir(raiz / "migrations/seguridad")
    nombres = [m.archivo for m in migraciones]
    assert "202612181310_usuario_atajos_inicio.up.sql" in nombres
    sql = (
        raiz / "migrations/seguridad/202612181310_usuario_atajos_inicio.up.sql"
    ).read_text(encoding="utf-8")
    assert "Organizacion.UsuarioAtajoInicio" in sql
    assert "Orden >= 1 AND Orden <= 12" in sql
