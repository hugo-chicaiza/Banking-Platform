"""CON-03 eliminar: borrado físico de una cuenta creada por error y nunca usada.

Sin BD: se monkeypatchea el repositorio y la conexión es un Mock con begin().
La auditoría de éxito se encola en la transacción (`_evento_encolado`).
"""

import json
from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.database.db import cooperativa
from app.core.security.operador import resolver_id_interno
from app.main import app
from app.modules.contabilidad import repository
from tests.sesion import simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad/cuentas-contables"
_URL = f"{_BASE}/2000"


def _cuenta(**cambios):
    """Fila de bloquear_cuenta_baja: un auxiliar creado por la cooperativa."""
    fila = {
        "id_cuenta_contable": 2000,
        "codigo_cuenta": "14020599",
        "id_cuenta_superior": 9,
        "saldo": Decimal("0.00"),
        "es_catalogo_regulador": False,
    }
    return {**fila, **cambios}


def _padre(**cambios):
    """Fila de bloquear_cuenta: la superior, no imputable porque tenía la hija."""
    fila = {
        "id_cuenta_contable": 9,
        "codigo_cuenta": "140205",
        "id_cuenta_superior": 5,
        "es_imputable": False,
        "saldo": Decimal("0.00"),
        "estado": True,
    }
    return {**fila, **cambios}


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def client(conn):
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def repo(monkeypatch):
    """Repositorio falso: la cuenta 2000 hija única de la 9, sin usos."""
    estado = {
        "cuentas": {2000: _cuenta()},
        "padres": {9: _padre()},
        "hijas": {9: {2000}},
        "con_movimientos": set(),
        "usos": {"en_uso": False, "parametrizada": False},
        "borradas": [],
        "marcadas": [],
        "orden": [],
    }

    def _superior_de(conn, id_cuenta):
        cuenta = estado["cuentas"].get(id_cuenta)
        return {"id_cuenta_superior": cuenta["id_cuenta_superior"]} if cuenta else None

    def _bloquear_padre(conn, id_cuenta):
        estado["orden"].append(f"bloquear_padre:{id_cuenta}")
        return estado["padres"].get(id_cuenta)

    def _bloquear_baja(conn, id_cuenta):
        estado["orden"].append(f"bloquear_cuenta:{id_cuenta}")
        return estado["cuentas"].get(id_cuenta)

    def _tiene_hijas(conn, id_cuenta):
        return bool(estado["hijas"].get(id_cuenta))

    def _tiene_movimientos(conn, id_cuenta):
        return id_cuenta in estado["con_movimientos"]

    def _usos(conn, id_cuenta):
        return dict(estado["usos"])

    def _eliminar(conn, id_cuenta):
        estado["orden"].append(f"eliminar:{id_cuenta}")
        cuenta = estado["cuentas"].pop(id_cuenta, None)
        if cuenta is None:
            return 0
        estado["borradas"].append(id_cuenta)
        estado["hijas"].get(cuenta["id_cuenta_superior"], set()).discard(id_cuenta)
        return 1

    def _marcar(conn, id_cuenta):
        estado["orden"].append(f"marcar:{id_cuenta}")
        estado["marcadas"].append(id_cuenta)
        return 1

    monkeypatch.setattr(repository, "cuenta_superior_de", _superior_de)
    monkeypatch.setattr(repository, "bloquear_cuenta", _bloquear_padre)
    monkeypatch.setattr(repository, "bloquear_cuenta_baja", _bloquear_baja)
    monkeypatch.setattr(repository, "tiene_hijas", _tiene_hijas)
    monkeypatch.setattr(repository, "tiene_movimientos", _tiene_movimientos)
    monkeypatch.setattr(repository, "usos_cuenta", _usos)
    monkeypatch.setattr(repository, "eliminar_cuenta", _eliminar)
    monkeypatch.setattr(repository, "marcar_imputable", _marcar)
    return estado


def _evento_encolado(conn):
    (contenido,) = [
        args[1]["contenido"]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]
    return json.loads(contenido)


def _sin_evento_encolado(conn):
    return not any(
        "INSERT Auditoria.EventoPendiente" in str(args[0])
        for args, _ in conn.execute.call_args_list
    )


def _error_bd(numero: int) -> IntegrityError:
    return IntegrityError(
        "DELETE ...",
        {"id": 2000},
        Exception(f"[23000] Conflicto con la restricción. ({numero}) (SQLExecDirectW)"),
    )


# ---------------------------------------------------------------------------
# Caso feliz
# ---------------------------------------------------------------------------


def test_baja_borra_la_cuenta_y_responde_204(client, conn, repo):
    r = client.delete(_URL)

    assert r.status_code == 204
    assert r.content == b""
    assert repo["borradas"] == [2000]
    conn.begin.assert_called_once()
    evento = _evento_encolado(conn)
    assert evento["correlacion"] == r.headers["X-Request-Id"]
    assert (evento["codigo"], evento["resultado"]) == (
        "CON_CUENTA_ELIMINADA",
        "Exitoso",
    )
    assert evento["tablaAfectada"] == "Contabilidad.CuentasContables"
    assert evento["idObjetivo"] == "2000"
    assert "codigo=14020599" in evento["descripcion"]


def test_baja_bloquea_la_superior_antes_que_la_cuenta(client, repo):
    """Mismo orden que el alta (padre y luego hija): no se bloquean en cruz."""
    assert client.delete(_URL).status_code == 204

    assert repo["orden"][:3] == [
        "bloquear_padre:9",
        "bloquear_cuenta:2000",
        "eliminar:2000",
    ]


@pytest.mark.parametrize("rol", ["CONTADOR", "ADMIN", "SUPERVISOR"])
def test_roles_de_escritura_eliminan(client, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))

    assert client.delete(_URL).status_code == 204
    assert repo["borradas"] == [2000]


@pytest.mark.parametrize(
    "rol", ["AUDITOR", "CAJERO", "ASESOR", "APROBADOR_CREDITO", "CUMPLIMIENTO"]
)
def test_otros_roles_reciben_403_sin_tocar_la_cuenta(client, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.delete(_URL)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"
    assert repo["borradas"] == []


def test_sin_registro_institucional_es_403(client, repo):
    """require_auth corta primero a un usuario sin vínculo (KeyUsuario)."""
    simular_sesion(app, replace(usuario_con_roles("CONTADOR"), id_interno=None))

    r = client.delete(_URL)

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_NO_REGISTRADO"
    assert repo["borradas"] == []


def test_exige_id_interno_como_la_edicion(client, repo):
    """Si el id interno no se resuelve, exigir_id_interno responde 403."""
    app.dependency_overrides[resolver_id_interno] = lambda: None

    r = client.delete(_URL)

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_INTERNO_NO_VINCULADO"
    assert repo["borradas"] == []


def test_fuera_de_la_matriz_es_403(client, repo):
    simular_sesion(app, replace(usuario_con_roles("CONTADOR"), id_agencia="002"))

    r = client.delete(_URL)

    assert r.status_code == 403
    assert r.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
    assert repo["borradas"] == []


# ---------------------------------------------------------------------------
# Errores
# ---------------------------------------------------------------------------


def test_cuenta_inexistente_es_404(client, conn, repo, eventos_auditados):
    r = client.delete(f"{_BASE}/77")

    assert r.status_code == 404
    assert r.json()["code"] == "CUENTA_NO_ENCONTRADA"
    assert r.headers["content-type"].startswith("application/problem+json")
    assert _sin_evento_encolado(conn)
    fallo = eventos_auditados[-1]
    assert (fallo.accion, fallo.resultado) == ("CON_CUENTA_ELIMINADA", "Fallido")


def test_cuenta_borrada_por_otra_peticion_es_404(client, repo, monkeypatch):
    monkeypatch.setattr(repository, "eliminar_cuenta", lambda conn, i: 0)

    r = client.delete(_URL)

    assert r.status_code == 404
    assert r.json()["code"] == "CUENTA_NO_ENCONTRADA"


@pytest.mark.parametrize(
    ("preparar", "code"),
    [
        (
            lambda e: e["cuentas"][2000].update(es_catalogo_regulador=True),
            "CUENTA_DEL_REGULADOR",
        ),
        (lambda e: e["hijas"].update({2000: {2001}}), "CUENTA_CON_SUBCUENTAS"),
        (
            lambda e: e["cuentas"][2000].update(saldo=Decimal("0.01")),
            "CUENTA_CON_SALDO",
        ),
        (
            lambda e: e["cuentas"][2000].update(saldo=Decimal("-5.00")),
            "CUENTA_CON_SALDO",
        ),
        (lambda e: e["usos"].update(en_uso=True), "CUENTA_EN_USO"),
        (lambda e: e["usos"].update(parametrizada=True), "CUENTA_PARAMETRIZADA"),
    ],
)
def test_reglas_de_la_baja_son_409_sin_borrar(client, conn, repo, preparar, code):
    preparar(repo)

    r = client.delete(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == code
    assert repo["borradas"] == [] and repo["marcadas"] == []
    assert _sin_evento_encolado(conn)


@pytest.mark.parametrize(
    "codigo", ["1", "14", "1402", "140205", "140205991", "14020599011"]
)
def test_codigo_que_no_es_auxiliar_es_del_regulador(client, conn, repo, codigo):
    """Misma regla que la edición: solo auxiliares de 8 o 10 dígitos. Los niveles 1,
    2, 4 y 6 son estructura del catálogo SEPS aunque no tengan EsCatalogoRegulador."""
    repo["cuentas"][2000].update(codigo_cuenta=codigo, es_catalogo_regulador=False)

    r = client.delete(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_DEL_REGULADOR"
    assert repo["borradas"] == []
    assert _sin_evento_encolado(conn)


@pytest.mark.parametrize("codigo", ["14020599", "1402059901"])
def test_auxiliar_de_8_o_10_digitos_se_borra(client, repo, codigo):
    repo["cuentas"][2000].update(codigo_cuenta=codigo)

    assert client.delete(_URL).status_code == 204
    assert repo["borradas"] == [2000]


def test_las_reglas_se_validan_en_el_orden_del_contrato(client, repo):
    """Con todo a la vez, gana el regulador; sin él, las subcuentas; y así."""
    repo["cuentas"][2000].update(es_catalogo_regulador=True, saldo=Decimal(1))
    repo["hijas"][2000] = {2001}
    repo["usos"].update(en_uso=True, parametrizada=True)
    esperados = [
        "CUENTA_DEL_REGULADOR",
        "CUENTA_CON_SUBCUENTAS",
        "CUENTA_CON_SALDO",
        "CUENTA_EN_USO",
        "CUENTA_PARAMETRIZADA",
    ]
    quitar = [
        lambda: repo["cuentas"][2000].update(es_catalogo_regulador=False),
        lambda: repo["hijas"].pop(2000),
        lambda: repo["cuentas"][2000].update(saldo=Decimal(0)),
        lambda: repo["usos"].update(en_uso=False),
        lambda: None,
    ]

    for esperado, siguiente in zip(esperados, quitar, strict=True):
        assert client.delete(_URL).json()["code"] == esperado
        siguiente()


def test_error_547_de_la_bd_es_cuenta_en_uso(client, conn, repo, monkeypatch):
    """Otra transacción referenció la cuenta entre las validaciones y el DELETE."""

    def _fk(conn, id_cuenta):
        raise _error_bd(547)

    monkeypatch.setattr(repository, "eliminar_cuenta", _fk)

    r = client.delete(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_EN_USO"
    assert "547" not in r.json()["detail"]
    assert "restricción" not in r.json()["detail"]
    assert _sin_evento_encolado(conn)


def test_error_de_bd_no_previsto_es_500_generico(client, repo, monkeypatch):
    def _caida(conn, id_cuenta):
        raise OperationalError("DELETE ...", {"id": 2000}, Exception("(08S01) caída"))

    monkeypatch.setattr(repository, "usos_cuenta", _caida)

    r = client.delete(_URL)

    assert r.status_code >= 500
    assert "DELETE" not in r.text and "caída" not in r.text


# ---------------------------------------------------------------------------
# Regla simétrica al alta: la superior vuelve a ser imputable
# ---------------------------------------------------------------------------


def test_superior_sin_hijas_ni_movimientos_vuelve_a_ser_imputable(client, conn, repo):
    assert client.delete(_URL).status_code == 204

    assert repo["marcadas"] == [9]
    assert repo["orden"][-2:] == ["eliminar:2000", "marcar:9"]
    descripcion = _evento_encolado(conn)["descripcion"]
    assert "padre_marcado=9 padre_es_imputable=0->1" in descripcion


@pytest.mark.parametrize(
    "preparar",
    [
        pytest.param(lambda e: e["hijas"][9].add(2002), id="otra-hija"),
        pytest.param(lambda e: e["con_movimientos"].add(9), id="con-movimientos"),
        pytest.param(
            lambda e: e["padres"][9].update(saldo=Decimal("3.00")), id="con-saldo"
        ),
        pytest.param(
            lambda e: e["padres"][9].update(es_imputable=True), id="ya-imputable"
        ),
    ],
)
def test_superior_que_no_cumple_no_se_toca(client, conn, repo, preparar):
    preparar(repo)

    assert client.delete(_URL).status_code == 204

    assert repo["borradas"] == [2000]
    assert repo["marcadas"] == []
    assert "padre_marcado" not in _evento_encolado(conn)["descripcion"]


def test_cuenta_sin_superior_se_borra_sin_marcar(client, repo):
    repo["cuentas"][2000].update(id_cuenta_superior=None)

    assert client.delete(_URL).status_code == 204

    assert repo["borradas"] == [2000]
    assert repo["marcadas"] == []
    assert not any(paso.startswith("bloquear_padre") for paso in repo["orden"])


def test_si_no_se_pudo_marcar_la_superior_no_lo_registra(
    client, conn, repo, monkeypatch
):
    monkeypatch.setattr(repository, "marcar_imputable", lambda conn, i: 0)

    assert client.delete(_URL).status_code == 204

    assert "padre_marcado" not in _evento_encolado(conn)["descripcion"]


# ---------------------------------------------------------------------------
# SQL del repositorio
# ---------------------------------------------------------------------------


def _sql_de(llamada):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None
    conn.execute.return_value.mappings.return_value.one.return_value = {
        "en_uso": 0,
        "parametrizada": 1,
    }
    conn.execute.return_value.rowcount = 1
    resultado = llamada(conn)
    return (
        resultado,
        str(conn.execute.call_args.args[0]),
        conn.execute.call_args.args[1],
    )


def test_repositorio_bloquea_la_cuenta_a_borrar():
    resultado, sql, params = _sql_de(lambda c: repository.bloquear_cuenta_baja(c, 2000))

    assert resultado is None
    assert "Contabilidad.CuentasContables WITH (UPDLOCK, HOLDLOCK)" in sql
    assert "EsCatalogoRegulador" in sql and "Saldo" in sql
    assert params == {"id": 2000}


def test_repositorio_lee_la_superior_sin_bloqueo():
    _, sql, params = _sql_de(lambda c: repository.cuenta_superior_de(c, 2000))

    assert "IdCuentaSuperior" in sql and "UPDLOCK" not in sql
    assert params == {"id": 2000}


def test_repositorio_usos_consulta_cada_fk_de_la_cuenta():
    resultado, sql, params = _sql_de(lambda c: repository.usos_cuenta(c, 2000))

    assert resultado == {"en_uso": False, "parametrizada": True}
    assert params == {"id": 2000}
    for tabla, columna in [
        ("Contabilidad.MovimientosContables", "IdCuentaContable"),
        ("Contabilidad.AsientoManualLinea", "IdCuentaContable"),
        ("Boveda.SolicitudMovimientoBoveda", "IdCuentaTransito"),
        ("Contabilidad.PlantillaAsientoDetalle", "IdCuentaContable"),
        ("Contabilidad.PlantillaBoveda", "IdCuentaDebito"),
        ("Contabilidad.PlantillaBoveda", "IdCuentaCredito"),
        ("Contabilidad.CuentaProducto", "IdCuentaContable"),
        ("Credito.Seguro", "IdCuentaContable"),
        ("Credito.Impuesto", "IdCuentaContable"),
        ("Transacciones.CategoriaServicio", "IdCuentaContable"),
        ("E201.LineaReclasificacion", "IdCuentaContable"),
    ]:
        assert f"FROM {tabla}" in sql
        assert f"{columna} = :id" in sql
        if tabla != "Contabilidad.MovimientosContables":
            # Las tablas que pueden no existir (p. ej. AsientoManualLinea, que trae
            # el #554) solo se consultan si existen
            assert f"OBJECT_ID(N'{tabla}', N'U') IS NOT NULL" in sql


def test_repositorio_borra_parametrizado():
    filas, sql, params = _sql_de(lambda c: repository.eliminar_cuenta(c, 2000))

    assert filas == 1
    assert "DELETE FROM Contabilidad.CuentasContables" in sql
    assert "WHERE IdCuentaContable = :id" in sql
    assert params == {"id": 2000}


def test_repositorio_marca_imputable_solo_sin_hijas():
    filas, sql, params = _sql_de(lambda c: repository.marcar_imputable(c, 9))

    assert filas == 1
    assert "SET EsImputable = 1" in sql
    assert "c.EsImputable = 0" in sql
    assert "NOT EXISTS" in sql and "h.IdCuentaSuperior = c.IdCuentaContable" in sql
    assert params == {"id": 9}
