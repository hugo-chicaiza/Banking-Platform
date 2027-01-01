import re
from datetime import UTC, datetime
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app.core.database import entidad
from app.core.trazabilidad import en_traza
from app.modules.auth import fallos_personal as f


@pytest.fixture
def eventos(monkeypatch):
    cfg = Mock(
        workos_eventos_personal=True,
        workos_client_id="cliente",
        workos_api_key=SecretStr("prueba"),
    )
    monkeypatch.setattr(f, "get_settings", lambda: cfg)
    monkeypatch.setattr(f, "_atribuciones", {})
    actual = entidad.Entidad(1, "org_a")
    monkeypatch.setattr(entidad, "resolver", lambda org: actual)
    motor = MagicMock()
    monkeypatch.setattr(f, "get_engine", lambda _: motor)
    procesar = Mock(return_value=True)
    registro = Mock()
    monkeypatch.setattr(f, "procesar", procesar)
    monkeypatch.setattr(f.audit, "registrar_en_transaccion", registro)
    cliente = httpx.Client
    peticiones = []
    respuestas = []

    def responder(request):
        peticiones.append(request)
        return respuestas.pop(0)

    monkeypatch.setattr(
        f.httpx,
        "Client",
        lambda **kw: cliente(transport=httpx.MockTransport(responder), **kw),
    )
    with entidad.en_entidad(actual), en_traza("prueba-1069"):
        yield cfg, motor, procesar, registro, peticiones, respuestas


def evento(*, id_evento="event_uno", user_id="user_uno"):
    return {
        "id": id_evento,
        "event": "authentication.password_failed",
        "created_at": datetime.now(UTC).isoformat(),
        "context": {"client_id": "cliente"},
        "data": {"organization_id": "org_a", "user_id": user_id, "status": "failed"},
    }


def test_fallo_anterior_al_login_no_reabre_contador(monkeypatch):
    from types import SimpleNamespace

    from app.modules.auth import acceso_personal as acceso

    conn = MagicMock()
    ingreso = datetime(2026, 12, 30, 11, 0)
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        UsuarioID=7, IngresoPersonalUTC=ingreso
    )
    conn.scalar.return_value = None
    registrar = Mock()
    monkeypatch.setattr(acceso, "evento", registrar)
    with entidad.en_entidad(entidad.Entidad(1, "org_a")):
        assert acceso.procesar(conn, "event_abc", "user_uno", True, origen=ingreso)
    assert conn.scalar.call_count == 1
    assert "UPDATE" not in str(conn.scalar.call_args.args[0])
    assert registrar.call_args.args[2:4] == ("Intento", False)


def pagina(datos, after=None):
    return httpx.Response(200, json={"data": datos, "list_metadata": {"after": after}})


def test_paginar_y_auditar_solo_una_vez(eventos, caplog):
    _, motor, procesar, registro, peticiones, respuestas = eventos
    procesar.side_effect = [True, False]
    e = evento()
    respuestas.extend([pagina([e], "event_uno"), pagina([e])])
    with caplog.at_level("INFO", logger=f.__name__):
        total = f.recibir()
    assert (total.procesados, total.modificados, total.errores) == (2, 1, 0)
    assert len(peticiones) == 2
    assert "organization_id" not in peticiones[0].url.params
    assert peticiones[1].url.params["after"] == "event_uno"
    for limite in ("range_start", "range_end"):
        # WorkOS exige el sufijo Z, y rechaza range_start junto al cursor.
        assert re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", peticiones[0].url.params[limite]
        )
        assert limite not in peticiones[1].url.params
    assert peticiones[1].url.params["events"] == peticiones[0].url.params["events"]
    assert registro.call_count == 1
    assert registro.call_args.args[0] is motor.begin.return_value.__enter__.return_value
    assert registro.call_args.args[1].correlacion == "prueba-1069"
    assert "user_uno" not in caplog.text


def test_rechazar_antes_de_abrir_sql(eventos):
    _, motor, _, _, _, respuestas = eventos
    e = evento()
    respuestas.append(
        pagina(
            [
                {},
                e | {"data": {}},
                e | {"data": e["data"] | {"status": "succeeded"}},
                e | {"context": {"client_id": "otro"}},
                e | {"context": {"client_id": "cliente", "organization_id": "otra"}},
                e | {"data": e["data"] | {"organization_id": "otra"}},
            ]
        )
    )
    assert f.recibir().errores == 5
    motor.begin.assert_not_called()


@pytest.mark.parametrize("codigo", [302, 401, 429, 503])
def test_error_remoto_no_filtra_ni_cuenta(eventos, codigo, caplog):
    _, motor, _, _, _, respuestas = eventos
    respuestas.append(
        httpx.Response(
            codigo, text="privado", headers={"location": "https://example.org"}
        )
    )
    assert f.recibir().errores == 1
    motor.begin.assert_not_called()
    assert "privado" not in caplog.text
    assert f"causa=WORKOS_HTTP_{codigo}" in caplog.text


@pytest.mark.parametrize(
    ("exc", "causa"),
    [
        (httpx.ReadTimeout("privado"), "WORKOS_TIEMPO_AGOTADO"),
        (httpx.ConnectError("privado"), "WORKOS_NO_DISPONIBLE"),
        (f.SQLAlchemyError("privado"), "ERROR_SQL"),
        (RuntimeError("privado"), "RuntimeError"),
    ],
)
def test_causa_sin_mensaje(eventos, monkeypatch, caplog, exc, causa):
    monkeypatch.setattr(f, "_leer", Mock(side_effect=exc))
    assert f.recibir().errores == 1
    assert f"causa={causa}" in caplog.text
    assert "privado" not in caplog.text


@pytest.mark.parametrize("campo", ["workos_client_id", "workos_api_key"])
def test_configuracion_incompleta(eventos, caplog, campo):
    cfg, _, _, _, peticiones, _ = eventos
    setattr(cfg, campo, SecretStr("") if campo == "workos_api_key" else "")
    assert f.recibir().errores == 1
    assert "causa=CONFIGURACION_INCOMPLETA" in caplog.text
    assert not peticiones


def test_respuesta_invalida(eventos, caplog):
    eventos[-1].append(httpx.Response(200, json={"privado": 1}))
    assert f.recibir().errores == 1
    assert "causa=RESPUESTA_INVALIDA" in caplog.text
    assert "privado" not in caplog.text


@pytest.mark.parametrize(
    ("contexto", "codigo"),
    [({}, "CLIENTE_AUSENTE:1"), ({"client_id": "ajeno"}, "CLIENTE_DISTINTO:1")],
)
def test_descarte_de_cliente_identificable(eventos, caplog, contexto, codigo):
    _, motor, _, _, _, respuestas = eventos
    respuestas.append(pagina([evento() | {"context": contexto}]))
    total = f.recibir()
    assert (total.procesados, total.modificados, total.errores) == (1, 0, 1)
    assert f"descartes={codigo}" in caplog.text
    assert "ajeno" not in caplog.text and "user_uno" not in caplog.text
    motor.begin.assert_not_called()


def test_parcial_distingue_la_etapa(monkeypatch, caplog):
    from app.core.tareas.ejecutor import Conteo
    from app.modules.auth import acceso_personal as acceso
    from app.modules.auth import avisos_personal

    motor = MagicMock()
    motor.begin.return_value.__enter__.return_value.scalars.return_value.all.return_value = []
    monkeypatch.setattr(acceso, "get_engine", lambda _: motor)
    monkeypatch.setattr(acceso.politica, "leer", lambda *_: (None,))
    monkeypatch.setattr(f, "recibir", lambda: Conteo(errores=1))
    monkeypatch.setattr(acceso, "despachar", lambda: 2)
    monkeypatch.setattr(avisos_personal, "enviar_pendientes", lambda: 3)
    with entidad.en_entidad(entidad.Entidad(1, "org_a")):
        assert acceso.ejecutar().errores == 6
    assert "errores_eventos=1 errores_revocaciones=2 errores_avisos=3" in caplog.text


def test_rollback_sin_avanzar_pagina(eventos):
    _, motor, _, registro, peticiones, respuestas = eventos
    registro.side_effect = f.SQLAlchemyError("privado")
    respuestas.append(pagina([evento()], "event_uno"))
    total = f.recibir()
    assert total.errores == 1 and total.modificados == 0
    assert len(peticiones) == 1
    assert motor.begin.return_value.__exit__.call_args.args[0] is f.SQLAlchemyError


@pytest.mark.parametrize(
    "caso",
    [
        "unica",
        "ninguna",
        "varias",
        "otra",
        "sin_usuario",
        "inactiva",
        "posterior",
        "paginada",
        "ajena",
        "error",
        "contexto",
        "mfa_succeeded",
    ],
)
def test_fallo_sin_organizacion(eventos, monkeypatch, caso):
    from types import SimpleNamespace

    _, motor, procesar, registro, _, respuestas = eventos
    e = evento()
    del e["data"]["organization_id"]
    if caso == "sin_usuario":
        del e["data"]["user_id"]
    if caso == "contexto":
        e["context"]["organization_id"] = "org_b"
    if caso == "mfa_succeeded":
        e["event"] = "authentication.mfa_succeeded"
    miembro = SimpleNamespace(
        user_id="user_ajeno" if caso == "ajena" else "user_uno",
        status="inactive" if caso == "inactiva" else "active",
        organization_id="org_b" if caso == "otra" else "org_a",
        created_at="2020-01-01T00:00:00Z",
        updated_at="2099-01-01T00:00:00Z"
        if caso == "posterior"
        else "2020-01-01T00:00:00Z",
    )
    filas = [] if caso == "ninguna" else [miembro]
    if caso == "varias":
        filas.append(SimpleNamespace(organization_id="org_b"))
    sdk = Mock()
    listar = sdk.user_management.list_organization_memberships
    listar.return_value = SimpleNamespace(
        data=filas,
        list_metadata=SimpleNamespace(after="otra" if caso == "paginada" else None),
    )
    if caso == "error":
        listar.side_effect = httpx.ReadTimeout("temporal")
    monkeypatch.setattr(f, "get_workos", lambda: sdk)
    respuestas.append(pagina([e]))
    total = f.recibir()
    if caso == "unica":
        listar.assert_called_once_with(
            user_id="user_uno", statuses=["active", "inactive", "pending"], limit=2
        )
        assert total.modificados == 1
        assert procesar.call_args.args[1:] == ("event_uno", "user_uno", True)
        registro.assert_called_once()
    else:
        assert total.modificados == 0
        motor.begin.assert_not_called()
        if caso in ("sin_usuario", "mfa_succeeded"):
            listar.assert_not_called()


def test_desactivado_y_organizacion_incorrecta(eventos, monkeypatch):
    cfg, _, _, _, peticiones, _ = eventos
    cfg.workos_eventos_personal = False
    assert f.recibir().procesados == 0
    cfg.workos_eventos_personal = True
    monkeypatch.setattr(entidad, "resolver", lambda _: entidad.Entidad(2, "org_a"))
    assert f.recibir().errores == 1
    assert not peticiones


def _sin_organizacion(monkeypatch, **cambios):
    from types import SimpleNamespace

    miembro = SimpleNamespace(
        user_id="user_uno",
        status="active",
        organization_id="org_a",
        created_at="2020-01-01T00:00:00Z",
        updated_at="2020-01-01T00:00:00Z",
    )
    sdk = Mock()
    listar = sdk.user_management.list_organization_memberships
    listar.return_value = SimpleNamespace(
        data=[miembro], list_metadata=SimpleNamespace(after=None)
    )
    monkeypatch.setattr(f, "get_workos", lambda: sdk)
    e = evento() | cambios
    del e["data"]["organization_id"]
    return e, miembro, listar


def test_membresia_se_consulta_una_vez_por_evento(eventos, monkeypatch):
    _, _, procesar, _, _, respuestas = eventos
    e, miembro, listar = _sin_organizacion(monkeypatch)
    respuestas.extend([pagina([e]), pagina([e])])
    assert f.recibir().modificados == 1
    # Un cambio posterior no reasigna un intento ya atribuido.
    miembro.organization_id = "org_b"
    procesar.return_value = False
    assert f.recibir().modificados == 0
    assert listar.call_count == 1 and procesar.call_count == 2


def test_error_de_membresia_se_reintenta(eventos, monkeypatch):
    respuestas = eventos[-1]
    e, _, listar = _sin_organizacion(monkeypatch)
    correcta = listar.return_value
    listar.side_effect = [httpx.ReadTimeout("temporal"), correcta]
    respuestas.extend([pagina([e]), pagina([e])])
    assert f.recibir().errores == 1
    assert f.recibir().modificados == 1


def test_atribucion_caduca_con_la_ventana(eventos, monkeypatch):
    respuestas = eventos[-1]
    e, _, listar = _sin_organizacion(monkeypatch)
    respuestas.extend([pagina([e]), pagina([e])])
    f.recibir()
    monkeypatch.setattr(f, "_atribuciones", {"event_uno": (0.0, "org_a")})
    f.recibir()
    assert listar.call_count == 2


def test_ingreso_solo_cuenta_los_fallos_del_titular(eventos, caplog):
    _, motor, procesar, registro, peticiones, respuestas = eventos
    ajeno = evento(id_evento="event_dos", user_id="user_dos")
    respuestas.append(pagina([ajeno, {"data": None}]))
    with caplog.at_level("INFO", logger=f.__name__):
        assert f.comprobar_ingreso("user_uno") is False
    # Sin fallos propios no se abre SQL.
    motor.begin.assert_not_called()
    respuestas.append(pagina([ajeno, evento()]))
    assert f.comprobar_ingreso("user_uno") is True
    assert procesar.call_args.args[1:] == ("event_uno", "user_uno", True)
    assert registro.call_count == 1 and len(peticiones) == 2
    assert "SEG_EVENTOS_INGRESO" in caplog.text and "user_uno" not in caplog.text


@pytest.mark.parametrize("codigo", [429, 503])
def test_ingreso_sin_eventos_disponibles_deja_constancia(eventos, caplog, codigo):
    eventos[-1].append(httpx.Response(codigo, text="privado"))
    assert f.comprobar_ingreso("user_uno") is False
    assert f"causa=WORKOS_HTTP_{codigo}" in caplog.text


@pytest.mark.parametrize("lento", ["páginas", "membresías"])
def test_ingreso_no_espera_mas_del_limite_total(eventos, monkeypatch, caplog, lento):
    """Sin el resultado no se ingresa. La consulta termina aparte y cuenta los fallos."""
    import threading
    import time

    liberar, contado = threading.Event(), threading.Event()
    _, _, procesar, _, _, respuestas = eventos
    procesar.side_effect = lambda *_, **__: contado.set() or True
    original = f._leer if lento == "páginas" else f._organizacion

    def esperar(*a, **k):
        assert liberar.wait(10)
        return original(*a, **k)

    monkeypatch.setattr(f, original.__name__, esperar)
    monkeypatch.setattr(f, "LIMITE_INGRESO", 0.1)
    respuestas.append(pagina([evento()]))
    inicio = time.monotonic()
    try:
        with pytest.raises(HTTPException) as rechazo:
            f.comprobar_ingreso("user_uno")
        assert rechazo.value.status_code == 503
        assert time.monotonic() - inicio < 2
        assert "causa=LIMITE_TOTAL_AGOTADO" in caplog.text
        assert not contado.is_set()
    finally:
        liberar.set()
    assert contado.wait(5)


def test_la_consulta_del_ingreso_conserva_entidad_y_traza(monkeypatch):
    from app.core.database import entidad
    from app.core.trazabilidad import en_traza, trace_id

    vistos = []
    monkeypatch.setattr(
        f,
        "_registrar",
        lambda *_, **__: (
            vistos.append((entidad.id_actual(), trace_id())) or f.Conteo(modificados=1)
        ),
    )
    for numero in (1, 2):
        with entidad.en_entidad(entidad.Entidad(numero)), en_traza(f"traza-{numero}"):
            assert f.comprobar_ingreso("user_uno") is True
    assert vistos == [(1, "traza-1"), (2, "traza-2")]


def test_ingreso_sin_consumo_de_eventos(eventos):
    eventos[0].workos_eventos_personal = False
    assert f.comprobar_ingreso("user_uno") is False
    assert not eventos[4]
