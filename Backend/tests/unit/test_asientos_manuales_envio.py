"""E4-04 (#383): envío del asiento manual a aprobación (E0-08).

Sin BD: se monkeypatchea el repositorio, la identidad de E0-08 (`actual`) y la cola de
aprobaciones (`servicio`). El envío vuelve a validar cuentas, agencia, día y mes, exige
el cuadre y deja el asiento PENDIENTE_APROBACION con la solicitud CON-ASIENTO-MANUAL.
"""

import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.contabilidad import asientos_manuales, repository, service
from tests.sesion import simular_sesion, usuario_con_roles


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


_BASE = "/api/v1/contabilidad/asientos"
_ENVIO = f"{_BASE}/7/envio"
_AHORA = datetime(2026, 11, 30, 10, 15)
_ROLES_ESCRITURA = ("CONTADOR", "ADMIN", "SUPERVISOR")


def _cabecera(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "numero_asiento": "B12",
        "estado": "BORRADOR",
        "origen": "MANUAL",
        "concepto": "Provisión de vacaciones",
        "id_agencia": "001",
        "fecha_asiento": date(2026, 11, 30),
        "id_fecha_contable": 330,
    }
    return {**fila, **cambios}


def _linea(id_, cuenta, lado, monto):
    return {
        "id_movimiento_contable": id_,
        "id_cuenta_contable": cuenta,
        "codigo_cuenta": "45010505" if cuenta == 931 else "25010505",
        "tipo_movimiento": lado,
        "monto": Decimal(monto),
        "id_transaccion": None,
        "id_agencia": "001",
    }


_LINEAS = [
    _linea(501, 931, "DEBITO", "150.25"),
    _linea(502, 1213, "CREDITO", "150.25"),
]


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
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def cola(monkeypatch):
    """Identidad y cola de E0-08 falsas: registran la solicitud creada."""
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
        estado["solicitudes"].append(
            (actor, codigo, objetivo, contenido, hoy, contexto)
        )
        return 900

    monkeypatch.setattr(aprobaciones, "actual", actual)
    monkeypatch.setattr(
        aprobaciones, "servicio", lambda: SimpleNamespace(solicitar=solicitar)
    )
    return estado


@pytest.fixture
def repo(monkeypatch):
    estado = {
        "asientos": {7: _cabecera()},
        "lineas": list(_LINEAS),
        "agencias": {"001", "002"},
        "dia_contable": True,
        "periodo_abierto": True,
        "cuentas": {931: _cuenta(), 1213: _cuenta(CodigoCuenta="25010505")},
        "en_curso": True,
        "pendientes": [],
        "devueltos": [],
        "error_devolver": None,
    }

    def marcar(conn, id_):
        estado["pendientes"].append(id_)
        estado["asientos"][id_] = {
            **estado["asientos"][id_],
            "estado": "PENDIENTE_APROBACION",
        }

    def devolver(conn, id_):
        if estado["error_devolver"] is not None:
            raise estado["error_devolver"]
        estado["devueltos"].append(id_)
        return 1

    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(
        repository, "bloquear_asiento", lambda c, i: estado["asientos"].get(i)
    )
    monkeypatch.setattr(
        repository, "lineas_borrador_manual", lambda c, i: estado["lineas"]
    )
    monkeypatch.setattr(
        repository, "agencia_activa", lambda c, a: a in estado["agencias"]
    )
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        lambda c, i: {
            "id_fecha_contable": i,
            "fecha": date(2026, 11, 30),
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
    monkeypatch.setattr(repository, "marcar_pendiente_manual", marcar)
    monkeypatch.setattr(repository, "volver_a_borrador_manual", devolver)
    monkeypatch.setattr(
        asientos_manuales, "solicitud_en_curso", lambda i: estado["en_curso"]
    )
    return estado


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


def _sin_cambios(repo, cola):
    assert repo["pendientes"] == []
    assert cola["solicitudes"] == []


# ---------------------------------------------------------------------------
# Caso feliz
# ---------------------------------------------------------------------------


def _estados_encolados(conn):
    return [
        json.loads(args[1]["contenido"])["cambios"]["estadoNuevo"]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]


def test_envio_sin_bandeja_revierte_antes_de_solicitar(
    client, conn, repo, cola, monkeypatch
):
    from app.core.security import operador

    def falla(*args, **kwargs):
        raise SQLAlchemyError("auditoria no disponible")

    monkeypatch.setattr(operador, "encolar_evento", falla)
    respuesta = client.post(_ENVIO)
    assert respuesta.status_code == 500
    assert "auditoria no disponible" not in respuesta.text
    assert not cola["solicitudes"]
    assert conn.begin.return_value.__exit__.call_args.args[0] is SQLAlchemyError
    conn.commit.assert_not_called()


@pytest.mark.parametrize("rol", _ROLES_ESCRITURA)
def test_envio_deja_pendiente_y_crea_la_solicitud(
    client, conn, repo, cola, eventos_auditados, rol
):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.post(_ENVIO)

    assert r.status_code == 202
    assert r.json() == {
        "idSolicitud": 900,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    assert repo["pendientes"] == [7]
    assert repo["devueltos"] == []
    assert _estados_encolados(conn) == ["PENDIENTE_APROBACION"]
    ((actor, codigo, objetivo, contenido, hoy, contexto),) = cola["solicitudes"]
    assert actor.sujeto == "user_prueba"
    assert codigo == "CON-ASIENTO-MANUAL"
    assert objetivo == Objetivo("AsientoContable", "7", "001")
    assert contenido == {"idAsientoContable": 7}
    assert hoy == date(2026, 11, 30)
    assert isinstance(contexto, ContextoAuditoria)
    # Primero se compromete el PENDIENTE; la solicitud se crea después (E0-08 prepara
    # en su propia conexión y no debe esperar este bloqueo)
    assert conn.begin.call_count == 1
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == (
        "CON_ASIENTO_MANUAL_ENVIADO",
        "Exitoso",
    )
    assert "solicitud=900" in evento.descripcion
    assert evento.id_registro == "7"


# ---------------------------------------------------------------------------
# Estado del asiento
# ---------------------------------------------------------------------------


def test_envio_de_asiento_inexistente_es_404(client, repo, cola):
    r = client.post(f"{_BASE}/99/envio")

    assert r.status_code == 404
    assert r.json()["code"] == "ASIENTO_NO_ENCONTRADO"
    _sin_cambios(repo, cola)


@pytest.mark.parametrize(
    "cabecera",
    [
        _cabecera(estado="PENDIENTE_APROBACION"),  # su solicitud sigue en curso
        _cabecera(estado="CONTABILIZADO"),
        _cabecera(estado="ANULADO"),
        _cabecera(estado="REVERSADO"),
        _cabecera(origen="BOVEDA"),
    ],
    ids=["pendiente-en-curso", "contabilizado", "anulado", "reversado", "no-manual"],
)
def test_envio_fuera_de_borrador_manual_es_409(client, repo, cola, cabecera):
    repo["asientos"][7] = cabecera

    r = client.post(_ENVIO)

    assert r.status_code == 409
    assert r.json()["code"] == "ASIENTO_NO_EDITABLE"
    _sin_cambios(repo, cola)
    assert repo["devueltos"] == []


def test_pendiente_sin_solicitud_en_curso_vuelve_a_borrador_y_se_envia(
    client, repo, cola
):
    # La solicitud anterior falló o el rechazo no se aplicó: no queda bloqueado
    repo["asientos"][7] = _cabecera(estado="PENDIENTE_APROBACION")
    repo["en_curso"] = False

    r = client.post(_ENVIO)

    assert r.status_code == 202
    assert repo["devueltos"] == [7]
    assert repo["pendientes"] == [7]


@pytest.mark.parametrize("operacion", ["editar", "anular"])
def test_pendiente_en_curso_no_se_edita_ni_se_anula(client, repo, cola, operacion):
    repo["asientos"][7] = _cabecera(estado="PENDIENTE_APROBACION")

    if operacion == "editar":
        r = client.put(
            f"{_BASE}/7",
            json={"concepto": "Otro", "idAgencia": "001", "lineas": []},
        )
    else:
        r = client.post(f"{_BASE}/7/anulacion", json={"motivo": "Ya no aplica"})

    assert r.status_code == 409
    assert r.json()["code"] == "ASIENTO_NO_EDITABLE"
    assert repo["devueltos"] == []


def test_pendiente_sin_solicitud_en_curso_se_puede_editar(
    client, repo, cola, monkeypatch
):
    repo["asientos"][7] = _cabecera(estado="PENDIENTE_APROBACION")
    repo["en_curso"] = False
    monkeypatch.setattr(repository, "id_tipo_asiento_manual", lambda *a: 41)
    monkeypatch.setattr(repository, "actualizar_borrador_manual", lambda *a: None)
    monkeypatch.setattr(repository, "reemplazar_lineas_manuales", lambda *a: None)
    monkeypatch.setattr(
        repository,
        "obtener_asiento",
        lambda c, i: {
            **_cabecera(),
            "id_tipo_asiento": 41,
            "total_debito": Decimal(0),
            "total_credito": Decimal(0),
            "id_asiento_reversion": None,
        },
    )

    r = client.put(
        f"{_BASE}/7", json={"concepto": "Otro", "idAgencia": "001", "lineas": []}
    )

    assert r.status_code == 200
    assert repo["devueltos"] == [7]


# ---------------------------------------------------------------------------
# Validaciones del envío
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "lineas",
    [
        [],
        [_LINEAS[0]],
        [_LINEAS[0], _linea(502, 1213, "CREDITO", "150.24")],
        [_LINEAS[0], _linea(502, 1213, "DEBITO", "150.25")],
    ],
    ids=["sin-lineas", "una-linea", "no-cuadra", "dos-debitos"],
)
def test_envio_sin_cuadre_es_422(client, repo, cola, lineas):
    repo["lineas"] = lineas

    r = client.post(_ENVIO)

    assert r.status_code == 422
    assert r.json()["code"] == "ASIENTO_NO_CUADRA"
    _sin_cambios(repo, cola)


def test_envio_cuadra_con_varias_lineas_por_lado(client, repo, cola):
    repo["lineas"] = [
        _linea(501, 931, "DEBITO", "100.00"),
        _linea(502, 931, "DEBITO", "50.25"),
        _linea(503, 1213, "CREDITO", "150.25"),
    ]

    assert client.post(_ENVIO).status_code == 202


@pytest.mark.parametrize(
    "cuenta",
    [
        None,
        _cuenta(Estado=False),
        _cuenta(EsImputable=False),
        _cuenta(TieneHijas=1),
        _cuenta(CodigoCuenta="45010"),
    ],
    ids=["inexistente", "inactiva", "no-imputable", "con-subcuentas", "nivel"],
)
def test_envio_con_cuenta_no_habilitada_es_409(client, repo, cola, cuenta):
    # Las cuentas pudieron cambiar desde que se guardó el borrador
    if cuenta is None:
        repo["cuentas"].pop(931)
    else:
        repo["cuentas"][931] = cuenta

    r = client.post(_ENVIO)

    assert r.status_code == 409
    assert r.json()["code"] == "CUENTA_CONTABLE_NO_HABILITADA"
    _sin_cambios(repo, cola)


def test_envio_con_cuenta_solo_automatica_es_422(client, repo, cola):
    repo["cuentas"][1213] = _cuenta(SoloAutomatica=True)

    r = client.post(_ENVIO)

    assert r.status_code == 422
    assert r.json()["code"] == "CUENTA_SOLO_AUTOMATICA"
    _sin_cambios(repo, cola)


@pytest.mark.parametrize("campo", ["dia_contable", "periodo_abierto"])
def test_envio_con_periodo_no_abierto_es_409(client, repo, cola, campo):
    repo[campo] = False

    r = client.post(_ENVIO)

    assert r.status_code == 409
    assert r.json()["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    _sin_cambios(repo, cola)


def test_envio_con_agencia_inactiva_es_422(client, repo, cola):
    simular_sesion(app, usuario_con_roles("ADMIN"))
    repo["asientos"][7] = _cabecera(id_agencia="009")

    r = client.post(_ENVIO)

    assert r.status_code == 422
    assert r.json()["code"] == "AGENCIA_INVALIDA"
    _sin_cambios(repo, cola)


def test_envio_de_otra_agencia_es_403(client, repo, cola):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    repo["asientos"][7] = _cabecera(id_agencia="002")

    r = client.post(_ENVIO)

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"
    _sin_cambios(repo, cola)


def test_envio_sin_acceso_de_ejecucion_en_e008_es_403(client, repo, cola):
    # El rol efectivo de E0-08 (WorkOS) ya no ejecuta CON-ASIENTO-MANUAL
    cola["roles"] = ("AUDITOR",)

    r = client.post(_ENVIO)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"
    _sin_cambios(repo, cola)


# ---------------------------------------------------------------------------
# La solicitud no se crea: el asiento vuelve a BORRADOR
# ---------------------------------------------------------------------------


def test_si_la_solicitud_falla_el_asiento_vuelve_a_borrador(
    client, conn, repo, cola, eventos_auditados
):
    cola["error"] = problema(409, "SOLICITUD_YA_PENDIENTE", "Ya existe.")

    r = client.post(_ENVIO)

    assert r.status_code == 409
    assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"
    assert repo["pendientes"] == [7]
    assert repo["devueltos"] == [7]
    assert _estados_encolados(conn) == ["PENDIENTE_APROBACION", "BORRADOR"]
    assert conn.begin.call_count == 2  # el envío y la compensación
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == (
        "CON_ASIENTO_MANUAL_ENVIADO",
        "Fallido",
    )


def test_si_la_compensacion_tambien_falla_se_responde_el_error_original(
    client, repo, cola
):
    # El asiento queda PENDIENTE sin solicitud y vuelve a BORRADOR al siguiente intento
    cola["error"] = problema(503, "OPERACION_NO_CONFIGURADA", "Revise.")
    repo["error_devolver"] = SQLAlchemyError("caída")

    r = client.post(_ENVIO)

    assert r.status_code == 503
    assert r.json()["code"] == "OPERACION_NO_CONFIGURADA"


# ---------------------------------------------------------------------------
# Manejador de E0-08: preparar y versión
# ---------------------------------------------------------------------------


@pytest.fixture
def pendiente(monkeypatch):
    llamadas: list[str] = []
    estado = {
        "cabecera": _cabecera(estado="PENDIENTE_APROBACION"),
        "lineas": list(_LINEAS),
    }
    monkeypatch.setattr(
        repository, "bloquear_contabilizacion", lambda c: llamadas.append("applock")
    )

    def bloquear(conn, id_):
        llamadas.append(f"asiento:{id_}")
        return estado["cabecera"]

    monkeypatch.setattr(repository, "bloquear_asiento", bloquear)
    monkeypatch.setattr(
        repository, "lineas_borrador_manual", lambda c, i: estado["lineas"]
    )
    return SimpleNamespace(llamadas=llamadas, estado=estado)


_OBJETIVO = Objetivo("AsientoContable", "7", "001")
_MANEJADOR = asientos_manuales.AprobacionAsientoManual()


def test_preparar_describe_el_asiento_sin_el_concepto(pendiente):
    plan = _MANEJADOR.preparar(MagicMock(), _OBJETIVO, {}, date(2026, 11, 30))

    assert pendiente.llamadas == ["applock", "asiento:7"]  # applock antes que la fila
    assert plan.contenido == {"idAsientoContable": 7}
    assert plan.antes == {"estado": "PENDIENTE_APROBACION", "numeroAsiento": "B12"}
    assert plan.despues == {
        "estado": "CONTABILIZADO",
        "fechaAsiento": "2026-11-30",
        "idAgencia": "001",
        "totalDebito": "150.25",
        "totalCredito": "150.25",
        "lineas": [
            {"codigoCuenta": "45010505", "tipoMovimiento": "DEBITO", "monto": "150.25"},
            {
                "codigoCuenta": "25010505",
                "tipoMovimiento": "CREDITO",
                "monto": "150.25",
            },
        ],
    }
    assert "Provisión" not in str(plan.despues)
    assert plan.version == _MANEJADOR.version(MagicMock(), _OBJETIVO)


def test_la_version_cambia_si_cambian_las_lineas_o_la_cabecera(pendiente):
    original = _MANEJADOR.version(MagicMock(), _OBJETIVO)
    pendiente.estado["lineas"] = [_LINEAS[0], _linea(502, 1213, "CREDITO", "150.20")]
    con_otra_linea = _MANEJADOR.version(MagicMock(), _OBJETIVO)
    pendiente.estado["cabecera"] = _cabecera(
        estado="PENDIENTE_APROBACION", concepto="Otro concepto"
    )
    con_otro_concepto = _MANEJADOR.version(MagicMock(), _OBJETIVO)

    assert len({original, con_otra_linea, con_otro_concepto}) == 3


@pytest.mark.parametrize(
    "cabecera",
    [
        None,
        _cabecera(),  # BORRADOR
        _cabecera(estado="CONTABILIZADO"),
        _cabecera(estado="PENDIENTE_APROBACION", origen="CAJA"),
        _cabecera(estado="PENDIENTE_APROBACION", id_agencia="002"),
    ],
    ids=["inexistente", "borrador", "contabilizado", "no-manual", "otra-agencia"],
)
def test_preparar_exige_el_asiento_pendiente(pendiente, cabecera):
    pendiente.estado["cabecera"] = cabecera

    with pytest.raises(HTTPException) as error:
        _MANEJADOR.preparar(MagicMock(), _OBJETIVO, {}, date(2026, 11, 30))

    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"


@pytest.mark.parametrize(
    "objetivo",
    [
        Objetivo("AsientoContable", "abc", "001"),
        Objetivo("AsientoContable", "0", "001"),
        Objetivo("AsientoContable", "2147483648", "001"),
        Objetivo("Cuenta", "7", "001"),
    ],
)
def test_objetivo_invalido_es_422(objetivo):
    with pytest.raises(HTTPException) as error:
        asientos_manuales.id_objetivo(objetivo)

    assert _codigo(error) == "OBJETIVO_INVALIDO"


def test_aplicar_sin_aprobador_no_se_usa():
    with pytest.raises(RuntimeError):
        _MANEJADOR.aplicar(MagicMock(), _OBJETIVO, {}, "user", 1)


# ---------------------------------------------------------------------------
# Solicitud en curso (SeguridadDB) y registro de la operación
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("fila", "esperado"), [(1, True), (None, False)])
def test_solicitud_en_curso_consulta_la_cola(monkeypatch, fila, esperado):
    motor = MagicMock()
    seg = motor.connect.return_value.__enter__.return_value
    seg.execute.return_value.scalar.return_value = fila
    monkeypatch.setattr(asientos_manuales, "get_engine", lambda base: motor)

    assert asientos_manuales.solicitud_en_curso(7) is esperado
    consulta, parametros = seg.execute.call_args.args
    assert "EnCurso = 1" in str(consulta)
    assert parametros == {
        "codigo": "CON-ASIENTO-MANUAL",
        "tipo": "AsientoContable",
        "id": "7",
    }


def test_sin_seguridad_el_asiento_no_se_libera(monkeypatch):
    motor = MagicMock()
    motor.connect.side_effect = SQLAlchemyError("caída")
    monkeypatch.setattr(asientos_manuales, "get_engine", lambda base: motor)

    assert asientos_manuales.solicitud_en_curso(7) is True


def test_operacion_registrada_como_la_migracion_de_seguridad():
    operacion = registro_inicial().obtener("CON-ASIENTO-MANUAL", "AsientoContable")

    assert operacion.base == "cooperativa"
    assert operacion.roles_ejecucion == frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
    assert operacion.permiso_aprobacion == "con-plantilla-aprobar"
    assert operacion.solicitud_directa is False  # solo por POST .../envio
    # Rechazada una solicitud, el asiento se puede volver a enviar
    assert operacion.solicitud_unica is False
    assert operacion.tabla_auditada == "Contabilidad.AsientoContable"


# ---------------------------------------------------------------------------
# Repositorio
# ---------------------------------------------------------------------------


def test_repositorio_marca_pendiente_solo_un_borrador_manual():
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = 1

    repository.marcar_pendiente_manual(conexion, 7)

    sql = " ".join(str(conexion.execute.call_args.args[0]).split())
    assert "SET Estado = 'PENDIENTE_APROBACION'" in sql
    assert "Estado = 'BORRADOR' AND Origen = 'MANUAL'" in sql
    conexion.execute.return_value.rowcount = 0
    with pytest.raises(RuntimeError):
        repository.marcar_pendiente_manual(conexion, 7)


@pytest.mark.parametrize("filas", [0, 1])
def test_repositorio_vuelve_a_borrador_es_idempotente(filas):
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = filas

    assert repository.volver_a_borrador_manual(conexion, 7) == filas
    sql = " ".join(str(conexion.execute.call_args.args[0]).split())
    assert "SET Estado = 'BORRADOR'" in sql
    assert "Estado = 'PENDIENTE_APROBACION' AND Origen = 'MANUAL'" in sql
