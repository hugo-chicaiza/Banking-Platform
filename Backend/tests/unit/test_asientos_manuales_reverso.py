"""E4-04 (#383) · CON-06: reverso de un asiento manual (CON-ASIENTO-REVERSO).

Sin BD: se monkeypatchean el repositorio, la identidad de E0-08 y su cola. Al
aprobarse corre el reverso del motor (asientos.reversar): contabiliza el espejo con
saldos y después marca REVERSADO el original, como exige el trigger 56003.
"""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.contabilidad import asientos, asientos_manuales, repository, service
from tests.sesion import simular_sesion, usuario_con_roles


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


_BASE = "/api/v1/contabilidad/asientos"
_REVERSO = f"{_BASE}/7/reverso"
_MOTIVO = {"motivo": "Se registró en la cuenta equivocada"}
_AHORA = datetime(2026, 12, 2, 9, 30)
_ROLES_ESCRITURA = ("CONTADOR", "ADMIN", "SUPERVISOR")
_OBJETIVO = Objetivo("AsientoContable", "7", "001")


def _cabecera(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "numero_asiento": "20261130-001-000005",
        "estado": "CONTABILIZADO",
        "origen": "MANUAL",
        "concepto": "Provisión de vacaciones",
        "id_agencia": "001",
        "fecha_asiento": date(2026, 11, 30),
        "id_fecha_contable": 330,
        "id_asiento_reversion": None,
    }
    return {**fila, **cambios}


def _movimiento(id_, cuenta, lado):
    return {
        "id_movimiento_contable": id_,
        "id_cuenta_contable": cuenta,
        "codigo_cuenta": "45010505",
        "tipo_movimiento": lado,
        "monto": Decimal("150.25"),
        "id_transaccion": None,
        "id_agencia": "001",
    }


def _cuenta(**cambios):
    fila = {
        "Estado": True,
        "EsImputable": True,
        "CodigoCuenta": "45010505",
        "SoloAutomatica": False,
        "TieneHijas": 0,
    }
    return {**fila, **cambios}


@pytest.fixture
def cola(monkeypatch):
    estado = {"solicitudes": [], "error": None, "roles": None}

    def actual(usuario):
        return Actor(
            usuario.id_usuario,
            "org_prueba",
            None,
            1,
            estado["roles"] or tuple(usuario.roles),
            frozenset(usuario.permisos),
            ("001",),
        )

    def solicitar(actor, codigo, objetivo, contenido, hoy, contexto):
        if estado["error"] is not None:
            raise estado["error"]
        estado["solicitudes"].append((codigo, objetivo, contenido, hoy))
        return 901

    monkeypatch.setattr(aprobaciones, "actual", actual)
    monkeypatch.setattr(
        aprobaciones, "servicio", lambda: SimpleNamespace(solicitar=solicitar)
    )
    return estado


@pytest.fixture
def repo(monkeypatch):
    estado = {
        "asientos": {7: _cabecera()},
        "movimientos": [
            _movimiento(10, 931, "DEBITO"),
            _movimiento(11, 1213, "CREDITO"),
        ],
        "cuentas": {931: _cuenta(), 1213: _cuenta(CodigoCuenta="25010505")},
        "dia_contable": True,
        "periodo_abierto": True,
    }
    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(repository, "id_fecha_contable", lambda c, f: 332)
    monkeypatch.setattr(repository, "fijar_dia_contable", lambda c, f: 332)
    monkeypatch.setattr(
        repository, "bloquear_asiento", lambda c, i: estado["asientos"].get(i)
    )
    monkeypatch.setattr(
        repository, "movimientos_asiento", lambda c, i: estado["movimientos"]
    )
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        lambda c, i: {
            "id_fecha_contable": i,
            "fecha": date(2026, 12, 2),
            "es_dia_contable": estado["dia_contable"],
        },
    )
    monkeypatch.setattr(
        repository, "periodo_abierto", lambda c, f: estado["periodo_abierto"]
    )
    monkeypatch.setattr(
        repository,
        "cuentas_asiento_manual",
        lambda c, ids: {i: estado["cuentas"][i] for i in ids if i in estado["cuentas"]},
    )
    return estado


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles, acceso_todas_agencias=False
        ),
    )
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# POST /asientos/{id}/reverso
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", _ROLES_ESCRITURA)
def test_reverso_crea_la_solicitud(client, repo, cola, eventos_auditados, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 202
    assert r.json() == {
        "idSolicitud": 901,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    assert cola["solicitudes"] == [
        (
            "CON-ASIENTO-REVERSO",
            _OBJETIVO,
            {"motivo": "Se registró en la cuenta equivocada", "idUsuario": 1},
            date(2026, 12, 2),
        )
    ]
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == (
        "CON_ASIENTO_REVERSO_SOLICITADO",
        "Exitoso",
    )
    assert "solicitud=901" in evento.descripcion
    assert "equivocada" not in evento.descripcion


def test_reverso_admite_motivo_de_300(client, repo, cola):
    r = client.post(_REVERSO, json={"motivo": "x" * 300})

    assert r.status_code == 202
    assert cola["solicitudes"][0][2]["motivo"] == "x" * 300


def test_reverso_de_asiento_inexistente_es_404(client, repo, cola):
    r = client.post(f"{_BASE}/99/reverso", json=_MOTIVO)

    assert r.status_code == 404
    assert r.json()["code"] == "ASIENTO_NO_ENCONTRADO"
    assert cola["solicitudes"] == []


@pytest.mark.parametrize(
    ("cabecera", "codigo"),
    [
        (_cabecera(origen="CAJA"), "ASIENTO_DE_OPERACION"),
        (_cabecera(origen="BOVEDA", estado="REVERSADO"), "ASIENTO_DE_OPERACION"),
        (_cabecera(estado="REVERSADO"), "ASIENTO_YA_REVERSADO"),
        (_cabecera(estado="BORRADOR"), "ASIENTO_NO_REVERSABLE"),
        (_cabecera(estado="PENDIENTE_APROBACION"), "ASIENTO_NO_REVERSABLE"),
        (_cabecera(estado="ANULADO"), "ASIENTO_NO_REVERSABLE"),
        (_cabecera(id_asiento_reversion=3), "ASIENTO_NO_REVERSABLE"),  # es un reverso
    ],
    ids=[
        "operacion",
        "operacion-reversada",
        "ya-reversado",
        "borrador",
        "pendiente",
        "anulado",
        "es-un-reverso",
    ],
)
def test_reverso_solo_de_un_manual_contabilizado(client, repo, cola, cabecera, codigo):
    repo["asientos"][7] = cabecera

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == codigo
    assert cola["solicitudes"] == []


@pytest.mark.parametrize("campo", ["dia_contable", "periodo_abierto"])
def test_reverso_con_el_dia_de_hoy_cerrado_es_409(client, repo, cola, campo):
    # El espejo se registra en el día contable vigente, no en el del original
    repo[campo] = False

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    assert cola["solicitudes"] == []


def test_reverso_con_cuenta_deshabilitada_es_409(client, repo, cola):
    repo["cuentas"][931] = _cuenta(Estado=False)

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_CONTABLE_NO_HABILITADA"
    assert cola["solicitudes"] == []


def test_reverso_con_cuenta_solo_automatica_es_422(client, repo, cola):
    repo["cuentas"][1213] = _cuenta(SoloAutomatica=True)

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 422
    assert r.json()["code"] == "CUENTA_SOLO_AUTOMATICA"


def test_reverso_de_otra_agencia_es_403(client, repo, cola):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    repo["asientos"][7] = _cabecera(id_agencia="002")

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    assert cola["solicitudes"] == []


def test_reverso_sin_acceso_de_ejecucion_en_e008_es_403(client, repo, cola):
    cola["roles"] = ("AUDITOR",)

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


def test_reverso_ya_solicitado_es_409(client, repo, cola, eventos_auditados):
    cola["error"] = problema(409, "SOLICITUD_YA_PENDIENTE", "Ya existe.")

    r = client.post(_REVERSO, json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"
    (evento,) = eventos_auditados
    assert evento.resultado == "Fallido"


# ---------------------------------------------------------------------------
# Manejador de E0-08
# ---------------------------------------------------------------------------


_MANEJADOR = asientos_manuales.ReversoAsientoManual()
_CONTENIDO = {"motivo": "  Cuenta equivocada  ", "idUsuario": 4}


@pytest.fixture
def original(monkeypatch):
    llamadas: list[str] = []
    estado = {"cabecera": _cabecera()}
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: llamadas.append("applock")
    )

    def bloquear(conn, id_):
        llamadas.append(f"asiento:{id_}")
        return estado["cabecera"]

    monkeypatch.setattr(repository, "bloquear_asiento", bloquear)
    return SimpleNamespace(llamadas=llamadas, estado=estado)


def test_preparar_el_reverso(original):
    plan = _MANEJADOR.preparar(MagicMock(), _OBJETIVO, _CONTENIDO, date(2026, 12, 2))

    assert original.llamadas == ["applock", "asiento:7"]
    assert plan.contenido == {
        "idAsientoContable": 7,
        "motivo": "Cuenta equivocada",
        "idUsuario": 4,
    }
    assert plan.antes["estado"] == "CONTABILIZADO"
    assert plan.despues["estado"] == "REVERSADO"
    assert plan.version == _MANEJADOR.version(MagicMock(), _OBJETIVO)


@pytest.mark.parametrize(
    "contenido",
    [
        {"idUsuario": 4},
        {"motivo": "   ", "idUsuario": 4},
        {"motivo": "x" * 301, "idUsuario": 4},
        {"motivo": 5, "idUsuario": 4},
    ],
    ids=["sin-motivo", "espacios", "301", "no-texto"],
)
def test_preparar_exige_un_motivo(original, contenido):
    with pytest.raises(HTTPException) as error:
        _MANEJADOR.preparar(MagicMock(), _OBJETIVO, contenido, date(2026, 12, 2))

    assert _codigo(error) == "MOTIVO_INVALIDO"


@pytest.mark.parametrize("usuario", [None, 0, "4", True])
def test_preparar_exige_quien_solicita(original, usuario):
    with pytest.raises(HTTPException) as error:
        _MANEJADOR.preparar(
            MagicMock(), _OBJETIVO, {"motivo": "x", "idUsuario": usuario}, date.today()
        )

    assert _codigo(error) == "CONTENIDO_INVALIDO"


def test_version_cambia_si_el_original_cambia(original):
    antes = _MANEJADOR.version(MagicMock(), _OBJETIVO)
    original.estado["cabecera"] = _cabecera(numero_asiento="20261130-001-000006")

    assert _MANEJADOR.version(MagicMock(), _OBJETIVO) != antes


@pytest.mark.parametrize(
    ("cabecera", "codigo"),
    [
        (_cabecera(estado="REVERSADO"), "ASIENTO_YA_REVERSADO"),
        (_cabecera(origen="CAJA"), "ASIENTO_DE_OPERACION"),
        (_cabecera(id_agencia="002"), "SOLICITUD_DESACTUALIZADA"),
    ],
)
def test_preparar_vuelve_a_validar_el_original(original, cabecera, codigo):
    original.estado["cabecera"] = cabecera

    with pytest.raises(HTTPException) as error:
        _MANEJADOR.version(MagicMock(), _OBJETIVO)

    assert _codigo(error) == codigo


def test_aplicar_usa_el_reverso_del_motor(monkeypatch):
    llamadas = []
    monkeypatch.setattr(
        asientos,
        "reversar",
        lambda conn, id_, motivo, *, actor: llamadas.append((id_, motivo, actor)) or 80,
    )

    _MANEJADOR.aplicar(MagicMock(), _OBJETIVO, _CONTENIDO, "user_contador", 901)

    # Quien solicitó queda como autor del espejo; el aprobador, en la solicitud
    assert llamadas == [(7, "Cuenta equivocada", 4)]


@pytest.mark.parametrize(
    ("numero", "codigo"),
    [
        (56008, "CUENTA_CONTABLE_NO_HABILITADA"),
        (56312, "CUENTA_SOLO_AUTOMATICA"),
        (56007, "PERIODO_CONTABLE_NO_ABIERTO"),
    ],
)
def test_aplicar_traduce_los_errores_de_la_base(monkeypatch, numero, codigo):
    def falla(*args, **kwargs):
        raise IntegrityError(
            "INSERT ...", {}, Exception(f"[42000] x ({numero}) (SQLExecDirectW)")
        )

    monkeypatch.setattr(asientos, "reversar", falla)

    with pytest.raises(HTTPException) as error:
        _MANEJADOR.aplicar(MagicMock(), _OBJETIVO, _CONTENIDO, "user_contador", 901)

    assert _codigo(error) == codigo


def test_operacion_de_reverso_registrada():
    operacion = registro_inicial().obtener("CON-ASIENTO-REVERSO", "AsientoContable")

    assert operacion.roles_ejecucion == frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
    assert operacion.permiso_aprobacion == "con-plantilla-aprobar"
    assert operacion.solicitud_directa is False
    assert operacion.evento_ejecucion == "CON_ASIENTO_MANUAL_REVERSADO"
    assert operacion.aplicar_con_aprobador is None  # aplica el manejador (motivo)


# ---------------------------------------------------------------------------
# El reverso del motor: espejo contabilizado antes de marcar REVERSADO (56003)
# ---------------------------------------------------------------------------


def test_motor_contabiliza_el_espejo_antes_de_marcar_el_original(repo, monkeypatch):
    orden: list[str] = []
    espejo: dict = {}

    def ejecutar(sql, parametros=None):
        orden.append(" ".join(str(sql).split()))
        resultado = MagicMock()
        resultado.mappings.return_value.one_or_none.return_value = {
            "IdTipoAsiento": 41,
            "IdAgencia": "001",
            "IdConceptoContable": None,
            "Origen": "MANUAL",
            "Estado": "CONTABILIZADO",
            "IdAsientoReversion": None,
            "IdTransaccion": None,
        }
        return resultado

    conexion = MagicMock()
    conexion.in_transaction.return_value = True
    conexion.execute.side_effect = ejecutar
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: orden.append("applock")
    )
    monkeypatch.setattr(
        repository,
        "cuenta_para_plantilla",
        lambda c, i: {**_cuenta(), "TieneHijas": 0},
    )

    def insertar(conn, datos):
        espejo.update(datos)
        orden.append("insertar_espejo")
        return 80

    monkeypatch.setattr(repository, "insertar_asiento_automatico", insertar)
    monkeypatch.setattr(
        repository,
        "insertar_lineas_asiento",
        lambda c, lineas: orden.append(f"lineas:{[l['lado'] for l in lineas]}"),
    )
    monkeypatch.setattr(
        repository,
        "contabilizar_asiento",
        lambda c, i: orden.append(f"contabilizar:{i}"),
    )

    _MANEJADOR.aplicar(conexion, _OBJETIVO, _CONTENIDO, "user_contador", 901)

    marcar = next(i for i, s in enumerate(orden) if "SET Estado='REVERSADO'" in s)
    assert orden.index("applock") == 0
    assert orden.index("contabilizar:80") < marcar  # con saldos, antes del original
    assert "lineas:['CREDITO', 'DEBITO']" in orden  # líneas invertidas
    assert espejo["original"] == 7
    assert espejo["fecha"] == date(2026, 12, 2)  # día contable vigente
    assert espejo["usuario"] == 4
    assert espejo["nombre"] == "Cuenta equivocada"
