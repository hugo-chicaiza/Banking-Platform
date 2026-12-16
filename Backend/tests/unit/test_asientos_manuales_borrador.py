"""E4-04 (#383): alta, edición y anulación del borrador de un asiento manual.

Sin BD: se monkeypatchea el repositorio y la conexión es un Mock con begin(). La
cabecera vive en AsientoContable desde el borrador (número provisional 'B' + n) y las
líneas en AsientoManualLinea. Las cuentas, la agencia y el período se validan al
guardar; el cuadre, al enviar (rama todavía pendiente).
"""

import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.database.db import cooperativa
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import asientos_manuales, repository, service
from tests.sesion import ID_AUDITORIA, simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad/asientos"
_BORRADOR = {
    "concepto": "Provisión de vacaciones de noviembre",
    "idAgencia": "001",
    "lineas": [
        {"idCuentaContable": 931, "tipoMovimiento": "DEBITO", "monto": 150.25},
        {"idCuentaContable": 1213, "tipoMovimiento": "CREDITO", "monto": "150.25"},
    ],
}
_MOTIVO = {"motivo": "Se registró en la cuenta equivocada"}
_AHORA = datetime(2026, 11, 30, 10, 15)
_ROLES_ESCRITURA = ("CONTADOR", "ADMIN", "SUPERVISOR")


def _cuenta(**cambios):
    fila = {
        "Estado": True,
        "EsImputable": True,
        "CodigoCuenta": "45010505",
        "SoloAutomatica": False,
        "TieneHijas": 0,
    }
    return {**fila, **cambios}


def _cabecera(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "estado": "BORRADOR",
        "origen": "MANUAL",
        "id_agencia": "001",
        "fecha_asiento": date(2026, 11, 30),
        "id_fecha_contable": 330,
    }
    return {**fila, **cambios}


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def client(conn, monkeypatch):
    # Alcance de CON-04/05: el ADMIN es global; el resto, solo su agencia operativa (001)
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles,
            acceso_todas_agencias=False,
        ),
    )
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def repo(monkeypatch):
    """Repositorio falso con registro de las escrituras."""
    estado = {
        "tipo": 41,
        "agencias": {"001", "002"},
        "dia_contable": True,
        "periodo_abierto": True,
        "cuentas": {931: _cuenta(), 1213: _cuenta(CodigoCuenta="25010505")},
        "asientos": {7: _cabecera()},
        "insertados": [],
        "lineas": [],
        "documentos": [],
        "actualizados": [],
        "anulados": [],
        "periodos": [],
        "error_insercion": None,
    }

    def insertar(conn, datos):
        if estado["error_insercion"] is not None:
            raise estado["error_insercion"]
        estado["insertados"].append(datos)
        return 50

    def periodo_abierto(conn, fecha):
        estado["periodos"].append(fecha)
        return estado["periodo_abierto"]

    def obtener_asiento(conn, id_asiento):
        cabecera = estado["asientos"].get(id_asiento) or _cabecera(
            id_asiento_contable=id_asiento
        )
        return {
            "id_asiento_contable": id_asiento,
            "numero_asiento": "B12",
            "fecha_asiento": cabecera["fecha_asiento"],
            "id_tipo_asiento": 41,
            "origen": "MANUAL",
            "concepto": "Provisión de vacaciones de noviembre",
            "total_debito": Decimal("0.00"),
            "total_credito": Decimal("0.00"),
            "estado": cabecera["estado"],
            "id_asiento_reversion": None,
            "id_agencia": cabecera["id_agencia"],
        }

    def anular(conn, id_asiento, motivo, actor):
        estado["anulados"].append((id_asiento, motivo, actor))
        estado["asientos"][id_asiento] = {
            **estado["asientos"][id_asiento],
            "estado": "ANULADO",
        }

    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(
        repository,
        "id_tipo_asiento_manual",
        lambda c, codigo: (
            9 if codigo == repository.TIPO_ASIENTO_APERTURA else estado["tipo"]
        ),
    )
    monkeypatch.setattr(
        repository, "agencia_activa", lambda c, a: a in estado["agencias"]
    )
    monkeypatch.setattr(repository, "id_fecha_contable", lambda c, f: 330)
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        lambda c, i: {
            "id_fecha_contable": i,
            "fecha": date(2026, 11, 30),
            "es_dia_contable": estado["dia_contable"],
        },
    )
    monkeypatch.setattr(repository, "periodo_abierto", periodo_abierto)
    monkeypatch.setattr(
        repository,
        "cuentas_asiento_manual",
        lambda c, ids: {i: estado["cuentas"][i] for i in ids if i in estado["cuentas"]},
    )
    monkeypatch.setattr(repository, "insertar_borrador_manual", insertar)
    monkeypatch.setattr(
        repository,
        "reemplazar_lineas_manuales",
        lambda c, i, lineas: estado["lineas"].append((i, lineas)),
    )
    monkeypatch.setattr(
        repository, "bloquear_asiento", lambda c, i: estado["asientos"].get(i)
    )
    monkeypatch.setattr(
        repository,
        "actualizar_borrador_manual",
        lambda c, i, concepto, agencia, tipo: estado["actualizados"].append(
            (i, concepto, agencia, tipo)
        ),
    )
    monkeypatch.setattr(
        repository,
        "reemplazar_documento_soporte",
        lambda c, i, documento: estado["documentos"].append((i, documento)),
    )
    monkeypatch.setattr(repository, "anular_borrador_manual", anular)
    monkeypatch.setattr(repository, "obtener_asiento", obtener_asiento)
    monkeypatch.setattr(repository, "movimientos_asiento", lambda c, i: [])
    monkeypatch.setattr(repository, "lineas_borrador_manual", lambda c, i: [])
    # Un PENDIENTE con su solicitud en curso no se edita ni se anula
    monkeypatch.setattr(asientos_manuales, "solicitud_en_curso", lambda i: True)
    return estado


def _evento_encolado(conn):
    (contenido,) = [
        args[1]["contenido"]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]
    return json.loads(contenido)


def _sin_escrituras(repo):
    assert repo["insertados"] == []
    assert repo["lineas"] == []
    assert repo["actualizados"] == []
    assert repo["anulados"] == []


def _error_bd(numero: int) -> DBAPIError:
    return IntegrityError(
        "INSERT ...", {}, Exception(f"[42000] mensaje ({numero}) (SQLExecDirectW)")
    )


# Cuentas que una línea manual no admite (409 CUENTA_CONTABLE_NO_HABILITADA)
_CUENTAS_NO_HABILITADAS = {
    "inexistente": None,
    "inactiva": _cuenta(Estado=False),
    "no-imputable": _cuenta(EsImputable=False),
    "con-subcuentas": _cuenta(TieneHijas=1),
    "nivel-no-imputable": _cuenta(CodigoCuenta="45010"),
}


def _con_cuenta(repo, cuenta):
    if cuenta is None:
        repo["cuentas"].pop(931)
    else:
        repo["cuentas"][931] = cuenta


# ---------------------------------------------------------------------------
# POST /asientos · alta del borrador
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", _ROLES_ESCRITURA)
def test_alta_guarda_cabecera_borrador_y_lineas(client, conn, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 201
    assert r.json() == {"idAsientoContable": 50}
    assert repo["insertados"] == [
        {
            "fecha": date(2026, 11, 30),
            "fecha_hora": _AHORA,
            "tipo": 41,
            "concepto": "Provisión de vacaciones de noviembre",
            "usuario": ID_AUDITORIA,  # exigir_id_interno
            "agencia": "001",
            "id_fecha": 330,
        }
    ]
    assert repo["lineas"] == [
        (
            50,
            [
                {
                    "orden": 1,
                    "cuenta": 931,
                    "lado": "DEBITO",
                    "monto": Decimal("150.25"),
                    "glosa": None,
                },
                {
                    "orden": 2,
                    "cuenta": 1213,
                    "lado": "CREDITO",
                    "monto": Decimal("150.25"),
                    "glosa": None,
                },
            ],
        )
    ]
    assert repo["periodos"] == [date(2026, 11, 30)]
    conn.begin.assert_called_once()
    evento = _evento_encolado(conn)
    assert (evento["codigo"], evento["resultado"]) == (
        "CON_ASIENTO_MANUAL_CREADO",
        "Exitoso",
    )
    assert evento["tablaAfectada"] == "Contabilidad.AsientoContable"
    assert evento["idObjetivo"] == "50"
    assert "Provisión" not in evento["descripcion"]  # sin texto libre en la auditoría


@pytest.mark.parametrize(
    "lineas",
    [
        [],
        [_BORRADOR["lineas"][0]],
        [
            {"idCuentaContable": 931, "tipoMovimiento": "DEBITO", "monto": 10},
            {"idCuentaContable": 1213, "tipoMovimiento": "CREDITO", "monto": 9},
        ],
    ],
    ids=["sin-lineas", "una-linea", "no-cuadra"],
)
def test_alta_admite_borrador_incompleto_o_sin_cuadrar(client, repo, lineas):
    # El mínimo de dos líneas y el cuadre (ASIENTO_NO_CUADRA) son del envío
    r = client.post(_BASE, json={**_BORRADOR, "lineas": lineas})

    assert r.status_code == 201
    assert len(repo["lineas"][0][1]) == len(lineas)


def test_asiento_de_apertura_usa_su_tipo_al_crear_y_al_editar(client, repo):
    apertura = {**_BORRADOR, "tipo": "APERTURA"}

    assert client.post(_BASE, json=apertura).status_code == 201
    assert client.put(f"{_BASE}/7", json=apertura).status_code == 200

    assert repo["insertados"][0]["tipo"] == 9
    assert repo["actualizados"][0][3] == 9


def test_alta_rechaza_un_tipo_desconocido(client, repo):
    r = client.post(_BASE, json={**_BORRADOR, "tipo": "MANUAL_RECLASIFICACION"})

    assert r.status_code == 400
    assert repo["insertados"] == []


def test_alta_repite_cuenta_en_varias_lineas(client, repo):
    lineas = [
        {"idCuentaContable": 931, "tipoMovimiento": "DEBITO", "monto": 5},
        {"idCuentaContable": 931, "tipoMovimiento": "DEBITO", "monto": 5},
        {"idCuentaContable": 1213, "tipoMovimiento": "CREDITO", "monto": 10},
    ]

    r = client.post(_BASE, json={**_BORRADOR, "lineas": lineas})

    assert r.status_code == 201
    assert [linea["orden"] for linea in repo["lineas"][0][1]] == [1, 2, 3]


@pytest.mark.parametrize(
    "cuenta", _CUENTAS_NO_HABILITADAS.values(), ids=list(_CUENTAS_NO_HABILITADAS)
)
def test_alta_con_cuenta_no_habilitada_es_409(client, repo, cuenta):
    _con_cuenta(repo, cuenta)

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_CONTABLE_NO_HABILITADA"
    _sin_escrituras(repo)


def test_alta_con_cuenta_solo_automatica_es_422(client, repo):
    repo["cuentas"][1213] = _cuenta(SoloAutomatica=True)

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 422
    assert r.json()["code"] == "CUENTA_SOLO_AUTOMATICA"
    _sin_escrituras(repo)


@pytest.mark.parametrize(
    ("campo", "valor"),
    [("dia_contable", False), ("periodo_abierto", False)],
    ids=["dia-no-contable", "mes-cerrado"],
)
def test_alta_con_periodo_no_abierto_es_409(client, repo, campo, valor):
    repo[campo] = valor

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    _sin_escrituras(repo)


def test_alta_con_agencia_inactiva_es_422(client, repo):
    simular_sesion(app, usuario_con_roles("ADMIN"))  # alcance global: pasa el alcance

    r = client.post(_BASE, json={**_BORRADOR, "idAgencia": "009"})

    assert r.status_code == 422
    assert r.json()["code"] == "AGENCIA_INVALIDA"
    _sin_escrituras(repo)


@pytest.mark.parametrize("rol", ["CONTADOR", "SUPERVISOR"])
def test_alta_fuera_de_la_agencia_operativa_es_403(client, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(_BASE, json={**_BORRADOR, "idAgencia": "002"})

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    _sin_escrituras(repo)


def test_admin_registra_en_otra_agencia(client, repo):
    simular_sesion(app, usuario_con_roles("ADMIN"))

    r = client.post(_BASE, json={**_BORRADOR, "idAgencia": "002"})

    assert r.status_code == 201
    assert repo["insertados"][0]["agencia"] == "002"


def test_alta_sin_tipo_manual_es_500_sin_detalle(client, repo):
    repo["tipo"] = None

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 500
    assert r.json()["code"] == "ERROR_INTERNO"
    _sin_escrituras(repo)


@pytest.mark.parametrize("numero", [56006, 56007])
def test_carrera_con_el_cierre_del_mes_es_409(client, repo, numero):
    # El trigger de AsientoContable rechaza la cabecera: mismo código que la validación
    repo["error_insercion"] = _error_bd(numero)

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"


def test_alta_en_un_dia_cerrado_es_409_dia_cerrado(client, repo):
    # trg_AsientoContable_DiaCerrado (E4-06, #384): THROW 56110
    repo["error_insercion"] = _error_bd(56110)

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_CERRADO"
    assert r.json()["detail"] == "El día contable está cerrado o en cierre."


def test_alta_fallida_queda_auditada(client, repo, eventos_auditados):
    repo["periodo_abierto"] = False

    client.post(_BASE, json=_BORRADOR)

    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CON_ASIENTO_MANUAL_CREADO", "Fallido")
    assert "motivo=PERIODO_CONTABLE_NO_ABIERTO" in evento.descripcion


def test_alta_sin_usuario_interno_es_403(client, repo):
    from dataclasses import replace

    simular_sesion(app, replace(usuario_con_roles("CONTADOR"), id_interno=None))

    r = client.post(_BASE, json=_BORRADOR)

    assert r.status_code == 403
    _sin_escrituras(repo)


# ---------------------------------------------------------------------------
# PUT /asientos/{id} · edición del borrador
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", _ROLES_ESCRITURA)
def test_edicion_reemplaza_cabecera_y_lineas(client, conn, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))
    cuerpo = {**_BORRADOR, "concepto": "Provisión corregida", "lineas": []}

    r = client.put(f"{_BASE}/7", json=cuerpo)

    assert r.status_code == 200
    assert r.json()["idAsientoContable"] == 7
    assert r.json()["estado"] == "BORRADOR"
    assert repo["actualizados"] == [(7, "Provisión corregida", "001", 41)]
    assert repo["lineas"] == [(7, [])]
    # La fecha del borrador no cambia: se valida su propio día contable
    assert repo["periodos"] == [date(2026, 11, 30)]
    evento = _evento_encolado(conn)
    assert evento["codigo"] == "CON_ASIENTO_MANUAL_EDITADO"
    assert evento["idObjetivo"] == "7"


def test_edicion_de_asiento_inexistente_es_404(client, repo):
    r = client.put(f"{_BASE}/99", json=_BORRADOR)

    assert r.status_code == 404
    assert r.json()["code"] == "ASIENTO_NO_ENCONTRADO"
    _sin_escrituras(repo)


@pytest.mark.parametrize(
    "cabecera",
    [
        _cabecera(estado="PENDIENTE_APROBACION"),
        _cabecera(estado="CONTABILIZADO"),
        _cabecera(estado="ANULADO"),
        _cabecera(estado="REVERSADO"),
        _cabecera(origen="BOVEDA"),  # borrador de otro módulo
    ],
    ids=["pendiente", "contabilizado", "anulado", "reversado", "no-manual"],
)
def test_edicion_fuera_de_borrador_manual_es_409(client, repo, cabecera):
    repo["asientos"][7] = cabecera

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "ASIENTO_NO_EDITABLE"
    _sin_escrituras(repo)


@pytest.mark.parametrize(
    ("campo", "valor"),
    [("dia_contable", False), ("periodo_abierto", False)],
    ids=["dia-no-contable", "mes-cerrado"],
)
def test_edicion_con_periodo_del_borrador_cerrado_es_409(client, repo, campo, valor):
    repo[campo] = valor

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    _sin_escrituras(repo)


@pytest.mark.parametrize(
    "cuenta", _CUENTAS_NO_HABILITADAS.values(), ids=list(_CUENTAS_NO_HABILITADAS)
)
def test_edicion_con_cuenta_no_habilitada_es_409(client, repo, cuenta):
    _con_cuenta(repo, cuenta)

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_CONTABLE_NO_HABILITADA"
    _sin_escrituras(repo)


def test_edicion_con_cuenta_solo_automatica_es_422(client, repo):
    repo["cuentas"][931] = _cuenta(SoloAutomatica=True)

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 422
    assert r.json()["code"] == "CUENTA_SOLO_AUTOMATICA"
    _sin_escrituras(repo)


def test_edicion_con_agencia_inactiva_es_422(client, repo):
    simular_sesion(app, usuario_con_roles("ADMIN"))

    r = client.put(f"{_BASE}/7", json={**_BORRADOR, "idAgencia": "009"})

    assert r.status_code == 422
    assert r.json()["code"] == "AGENCIA_INVALIDA"
    _sin_escrituras(repo)


def test_edicion_de_borrador_de_otra_agencia_es_403(client, repo):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    repo["asientos"][7] = _cabecera(id_agencia="002")

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    _sin_escrituras(repo)


def test_edicion_hacia_otra_agencia_es_403(client, repo):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))

    r = client.put(f"{_BASE}/7", json={**_BORRADOR, "idAgencia": "002"})

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    _sin_escrituras(repo)


@pytest.mark.parametrize("numero", [56006, 56007])
def test_edicion_rechazada_por_el_trigger_es_409(client, repo, monkeypatch, numero):
    def falla(conn, i, concepto, agencia, tipo):
        raise _error_bd(numero)

    monkeypatch.setattr(repository, "actualizar_borrador_manual", falla)

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"


def test_edicion_en_un_dia_cerrado_es_409_dia_cerrado(client, repo, monkeypatch):
    def falla(conn, i, concepto, agencia, tipo):
        raise _error_bd(56110)

    monkeypatch.setattr(repository, "actualizar_borrador_manual", falla)

    r = client.put(f"{_BASE}/7", json=_BORRADOR)

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_CERRADO"


# ---------------------------------------------------------------------------
# POST /asientos/{id}/anulacion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", _ROLES_ESCRITURA)
def test_anulacion_deja_anulado_y_guarda_el_motivo(client, conn, repo, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(f"{_BASE}/7/anulacion", json=_MOTIVO)

    assert r.status_code == 200
    assert r.json()["estado"] == "ANULADO"
    assert r.json()["numeroAsiento"] == "B12"  # conserva el número provisional
    assert repo["anulados"] == [
        (7, "Se registró en la cuenta equivocada", ID_AUDITORIA)
    ]
    evento = _evento_encolado(conn)
    assert evento["codigo"] == "CON_ASIENTO_MANUAL_ANULADO"
    assert evento["idObjetivo"] == "7"
    # El motivo es texto libre: va a AsientoManualAnulacion, no a la auditoría
    assert "equivocada" not in json.dumps(evento)


def test_anulacion_admite_motivo_de_300(client, repo):
    r = client.post(f"{_BASE}/7/anulacion", json={"motivo": "x" * 300})

    assert r.status_code == 200
    assert repo["anulados"][0][1] == "x" * 300


def test_anulacion_de_asiento_inexistente_es_404(client, repo):
    r = client.post(f"{_BASE}/99/anulacion", json=_MOTIVO)

    assert r.status_code == 404
    assert r.json()["code"] == "ASIENTO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    "cabecera",
    [
        _cabecera(estado="PENDIENTE_APROBACION"),
        _cabecera(estado="CONTABILIZADO"),
        _cabecera(estado="ANULADO"),
        _cabecera(origen="CAJA"),
    ],
    ids=["pendiente", "contabilizado", "anulado", "no-manual"],
)
def test_anulacion_fuera_de_borrador_manual_es_409(client, repo, cabecera):
    repo["asientos"][7] = cabecera

    r = client.post(f"{_BASE}/7/anulacion", json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == "ASIENTO_NO_EDITABLE"
    assert repo["anulados"] == []


def test_anulacion_con_mes_cerrado_es_409(client, repo):
    # El trigger del mes cerrado (56007) tampoco deja tocar el borrador
    repo["periodo_abierto"] = False

    r = client.post(f"{_BASE}/7/anulacion", json=_MOTIVO)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    assert repo["anulados"] == []


def test_anulacion_de_borrador_de_otra_agencia_es_403(client, repo):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    repo["asientos"][7] = _cabecera(id_agencia="002")

    r = client.post(f"{_BASE}/7/anulacion", json=_MOTIVO)

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    assert repo["anulados"] == []


# ---------------------------------------------------------------------------
# Repositorio: SQL de las escrituras (sin BD, se revisa el texto y los parámetros)
# ---------------------------------------------------------------------------


def _sql(llamada) -> str:
    return " ".join(str(llamada.args[0]).split())


def test_repositorio_inserta_borrador_con_numero_provisional():
    conexion = MagicMock()
    conexion.execute.return_value.scalar_one.return_value = 50

    assert repository.insertar_borrador_manual(conexion, {"fecha": None}) == 50
    sql = _sql(conexion.execute.call_args)
    assert "NEXT VALUE FOR Contabilidad.SeqBorradorAsiento" in sql
    assert "CONCAT('B', @n)" in sql
    assert "'MANUAL', :concepto, 0, 0, 'BORRADOR', :usuario" in sql


def test_repositorio_reemplaza_lineas_del_borrador():
    conexion = MagicMock()
    lineas = [{"orden": 1, "cuenta": 931, "lado": "DEBITO", "monto": Decimal("1.00")}]

    repository.reemplazar_lineas_manuales(conexion, 7, lineas)

    borrar, insertar = conexion.execute.call_args_list
    assert "DELETE FROM Contabilidad.AsientoManualLinea" in _sql(borrar)
    assert borrar.args[1] == {"id": 7}
    assert "INSERT INTO Contabilidad.AsientoManualLinea" in _sql(insertar)
    assert insertar.args[1] == [{**lineas[0], "asiento": 7}]


_DOCUMENTO = {"tipo": "Factura", "numero": "001-001-000012345"}


@pytest.mark.parametrize("metodo", ["post", "put"])
def test_guarda_la_glosa_y_el_documento_de_soporte(client, repo, metodo):
    primera, *resto = _BORRADOR["lineas"]
    cuerpo = {
        **_BORRADOR,
        "lineas": [{**primera, "glosa": "  Vacaciones de caja "}, *resto],
        "documentoSoporte": _DOCUMENTO,
    }
    url, id_, estado = (_BASE, 50, 201) if metodo == "post" else (f"{_BASE}/7", 7, 200)

    r = client.request(metodo, url, json=cuerpo)

    assert r.status_code == estado
    ((_, lineas),) = repo["lineas"]
    assert [linea["glosa"] for linea in lineas] == ["Vacaciones de caja", None]
    assert repo["documentos"] == [(id_, _DOCUMENTO)]


def test_editar_sin_documento_lo_quita(client, repo):
    assert client.put(f"{_BASE}/7", json=_BORRADOR).status_code == 200
    assert repo["documentos"] == [(7, None)]


@pytest.mark.parametrize(
    "cambio",
    [
        {"documentoSoporte": {"tipo": "Factura"}},
        {"documentoSoporte": {"tipo": " ", "numero": "1"}},
        {"documentoSoporte": {"tipo": "Factura", "numero": "9" * 61}},
        {"lineas": [{**_BORRADOR["lineas"][0], "glosa": "x" * 201}]},
        {"lineas": [{**_BORRADOR["lineas"][0], "glosa": "   "}]},
    ],
    ids=["sin-numero", "tipo-vacio", "numero-largo", "glosa-larga", "glosa-vacia"],
)
def test_glosa_o_documento_invalidos_no_guardan_nada(client, repo, cambio):
    r = client.post(_BASE, json={**_BORRADOR, **cambio})

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"
    _sin_escrituras(repo)
    assert repo["documentos"] == []


def test_repositorio_reemplaza_el_documento():
    conexion = MagicMock()

    repository.reemplazar_documento_soporte(conexion, 7, _DOCUMENTO)

    borrar, insertar = conexion.execute.call_args_list
    assert "DELETE FROM Contabilidad.AsientoDocumentoSoporte" in _sql(borrar)
    assert "INSERT INTO Contabilidad.AsientoDocumentoSoporte" in _sql(insertar)
    assert insertar.args[1] == {"id": 7, **_DOCUMENTO}


def test_repositorio_sin_lineas_solo_borra():
    conexion = MagicMock()

    repository.reemplazar_lineas_manuales(conexion, 7, [])

    (borrar,) = conexion.execute.call_args_list
    assert "DELETE" in _sql(borrar)


def test_repositorio_anula_solo_un_borrador_manual_y_guarda_el_motivo():
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = 1

    repository.anular_borrador_manual(conexion, 7, "motivo", 3)

    anular, motivo = conexion.execute.call_args_list
    assert "SET Estado = 'ANULADO'" in _sql(anular)
    assert "Estado = 'BORRADOR' AND Origen = 'MANUAL'" in _sql(anular)
    assert "INSERT INTO Contabilidad.AsientoManualAnulacion" in _sql(motivo)
    assert motivo.args[1] == {"id": 7, "motivo": "motivo", "actor": 3}


@pytest.mark.parametrize("funcion", ["anular", "actualizar"])
def test_repositorio_detecta_cambio_de_estado_concurrente(funcion):
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = 0

    with pytest.raises(RuntimeError):
        if funcion == "anular":
            repository.anular_borrador_manual(conexion, 7, "motivo", 3)
        else:
            repository.actualizar_borrador_manual(conexion, 7, "c", "001", 41)


def test_repositorio_cuentas_sin_ids_no_consulta():
    conexion = MagicMock()

    assert repository.cuentas_asiento_manual(conexion, []) == {}
    conexion.execute.assert_not_called()


def test_repositorio_tipo_manual_por_codigo():
    conexion = MagicMock()
    conexion.execute.return_value.mappings.return_value.first.return_value = {
        "IdTipoAsiento": 41
    }

    assert repository.id_tipo_asiento_manual(conexion) == 41
    sql = _sql(conexion.execute.call_args)
    assert "EsManual = 1 AND Estado = 'A'" in sql
    assert conexion.execute.call_args.args[1] == {"codigo": "ASIENTO_MANUAL"}
