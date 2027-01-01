"""Pruebas unitarias de entidad en curso en perfil de organización, ATM y auth."""

import hashlib
import json
import secrets
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine, text

from app.core.api.middleware import TraceIdMiddleware
from app.core.config.settings import Settings
from app.core.database import entidad
from app.core.security import auth as security_auth
from app.modules.atm import router as atm_router
from app.modules.atm import session as atm_session
from app.modules.atm import terminal_auth
from app.modules.atm.schemas import AtmSaldoResponse, CuentaATM
from app.modules.atm.service import AccesoATMValidado
from app.modules.auth import politica_roles
from app.modules.organizacion import repository as org_repo
from app.modules.organizacion import service as org_service
from scripts.atm_terminal_credentials import actualizar_registro


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.fixture
def conn_entidades():
    motor = create_engine("sqlite:///:memory:")
    with motor.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Organizacion"))
        conn.execute(
            text("""
            CREATE TABLE Organizacion.Entidad (
                IdEntidad INTEGER PRIMARY KEY,
                RUC TEXT NOT NULL,
                RazonSocial TEXT NOT NULL,
                NombreComercial TEXT,
                TipoOrganizacion TEXT NOT NULL,
                Segmento INTEGER,
                NumeroResolucionSEPS TEXT,
                FechaConstitucion DATE NOT NULL,
                RepresentanteLegal TEXT NOT NULL,
                IdentificacionRepresentante TEXT NOT NULL,
                Telefono TEXT,
                Email TEXT,
                SitioWeb TEXT,
                Estado TEXT NOT NULL,
                FechaRegistro DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                ModificadoPor INTEGER NOT NULL,
                CodigoInterno TEXT,
                Direccion TEXT,
                CodigosControl TEXT,
                DatosAdicionales TEXT,
                TipoCooperativa TEXT,
                ReferenciaAutorizacionTerceros TEXT
            )
            """)
        )
        yield conn
    motor.dispose()


def _datos_entidad(ruc: str, razon: str, comercial: str) -> dict:
    return {
        "ruc": ruc,
        "razon_social": razon,
        "nombre_comercial": comercial,
        "tipo_organizacion": "Cooperativa de Ahorro y Credito",
        "segmento": 2,
        "numero_resolucion_seps": None,
        "fecha_constitucion": date(2000, 1, 1),
        "representante_legal": "Representante",
        "identificacion_representante": "1710034065",
        "telefono": "022345678",
        "email": "info@example.com",
        "sitio_web": "https://example.com",
        "estado": "A",
    }


def test_perfil_filtra_e_inserta_por_entidad_en_curso_con_dos_entidades(conn_entidades):
    with entidad.en_entidad(entidad.Entidad(1)):
        org_repo.insertar_entidad(
            conn_entidades,
            _datos_entidad("1790000000001", "Cooperativa Uno", "Coop Uno"),
            10,
        )
    with entidad.en_entidad(entidad.Entidad(2)):
        org_repo.insertar_entidad(
            conn_entidades,
            _datos_entidad("1790000000002", "Cooperativa Dos", "Coop Dos"),
            20,
        )

    with entidad.en_entidad(entidad.Entidad(1)):
        uno = org_repo.obtener_entidad(conn_entidades)
        pres_uno = org_repo.obtener_presentacion_entidad(conn_entidades)
        org_repo.actualizar_entidad(
            conn_entidades, {"nombre_comercial": "Coop Uno Editada"}, 11
        )
        uno_editada = org_repo.obtener_entidad(conn_entidades)

    with entidad.en_entidad(entidad.Entidad(2)):
        dos = org_repo.obtener_entidad(conn_entidades)
        pres_dos = org_repo.obtener_presentacion_entidad(conn_entidades)

    assert uno is not None and uno["id_entidad"] == 1
    assert pres_uno is not None and pres_uno["nombre_comercial"] == "Coop Uno"
    assert uno_editada is not None
    assert uno_editada["nombre_comercial"] == "Coop Uno Editada"
    assert uno_editada["modificado_por"] == 11

    assert dos is not None and dos["id_entidad"] == 2
    assert dos["nombre_comercial"] == "Coop Dos"
    assert dos["modificado_por"] == 20
    assert pres_dos is not None and pres_dos["nombre_comercial"] == "Coop Dos"


def test_perfil_sin_entidad_usa_unica_activa_y_rechaza_varias_activas(
    conn_entidades, monkeypatch
):
    with entidad.en_entidad(entidad.Entidad(2)):
        org_repo.insertar_entidad(
            conn_entidades,
            _datos_entidad("1790000000002", "Cooperativa Dos", "Coop Dos"),
            20,
        )

    monkeypatch.setattr(entidad, "entidades_activas", lambda: [entidad.Entidad(2)])
    assert entidad.actual() is None
    unica = org_repo.obtener_entidad(conn_entidades)
    assert unica is not None and unica["id_entidad"] == 2

    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1), entidad.Entidad(2)],
    )
    with pytest.raises(entidad.EntidadNoResuelta):
        org_repo.obtener_presentacion_entidad(conn_entidades)
    with pytest.raises(entidad.EntidadNoResuelta):
        org_repo.obtener_entidad(conn_entidades)
    with pytest.raises(entidad.EntidadNoResuelta):
        org_repo.actualizar_entidad(conn_entidades, {"nombre_comercial": "X"}, 1)
    with pytest.raises(entidad.EntidadNoResuelta):
        org_repo.insertar_entidad(
            conn_entidades,
            _datos_entidad("1790000000003", "Cooperativa Tres", "Coop Tres"),
            1,
        )


def _crear_registro_terminal(tmp_path, monkeypatch, *, entidad_id: int | None = None):
    path = tmp_path / "registro.json"
    cred_id = secrets.token_urlsafe(12)
    secreto = secrets.token_urlsafe(32)
    ahora = datetime.now(UTC)
    entrada = {
        "codigoATM": "ATM00001",
        "sha256": hashlib.sha256(secreto.encode()).hexdigest(),
        "enabled": True,
        "notBefore": (ahora - timedelta(minutes=1)).isoformat(),
        "expiresAt": (ahora + timedelta(days=1)).isoformat(),
        "auditUserId": 900,
    }
    if entidad_id is not None:
        entrada["entidad"] = entidad_id
    path.write_text(json.dumps({cred_id: entrada}), encoding="utf-8")
    settings = Settings.model_construct(atm_terminal_credentials_file=str(path))
    monkeypatch.setattr(terminal_auth, "get_settings", lambda: settings)
    return path, (cred_id + "." + secreto).encode(), cred_id, entrada


def test_registro_credencial_entidad_por_defecto_y_validacion():
    ahora = datetime.now(UTC)
    base = {
        "codigoATM": "ATM00001",
        "sha256": "a" * 64,
        "enabled": True,
        "notBefore": ahora.isoformat(),
        "expiresAt": (ahora + timedelta(hours=1)).isoformat(),
        "auditUserId": 1,
    }
    assert terminal_auth.RegistroCredencial.model_validate(base).entidad is None
    assert (
        terminal_auth.RegistroCredencial.model_validate({**base, "entidad": 2}).entidad
        == 2
    )
    for invalida in (0, -1, True, "2"):
        with pytest.raises(ValidationError):
            terminal_auth.RegistroCredencial.model_validate(
                {**base, "entidad": invalida}
            )


def test_terminal_de_entidad_inactiva_o_registro_no_disponible_rechazada(
    tmp_path, monkeypatch
):
    _, credencial, _, _ = _crear_registro_terminal(tmp_path, monkeypatch, entidad_id=2)

    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1, activa=True)],
    )
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        pytest.raises(HTTPException) as exc,
    ):
        terminal_auth.autenticar_credencial(credencial)
        assert exc.value.status_code == 401
        assert _codigo(exc) == "TERMINAL_NO_AUTORIZADO"

    def sin_registro():
        raise entidad.RegistroNoDisponible

    monkeypatch.setattr(entidad, "entidades_activas", sin_registro)
    with pytest.raises(HTTPException) as exc_503:
        terminal_auth.autenticar_credencial(credencial)
    assert exc_503.value.status_code == 503
    assert _codigo(exc_503) == "ATM_AUTH_NO_DISPONIBLE"


def test_terminal_fija_su_entidad_al_autenticar_y_revalidar(tmp_path, monkeypatch):
    _, credencial, _, _ = _crear_registro_terminal(tmp_path, monkeypatch, entidad_id=2)
    entidad_1 = entidad.Entidad(1, "org_uno", True)
    entidad_2 = entidad.Entidad(2, "org_dos", True)
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad_1, entidad_2],
    )

    token = entidad.abrir_contexto()
    try:
        assert entidad.actual() is None
        terminal = terminal_auth.autenticar_credencial(credencial)
        assert terminal.entidad == 2
        assert entidad.actual() == entidad_2

        terminal_auth.revalidar_terminal(terminal)
        assert entidad.actual() == entidad_2

        # Si la petición ya tiene otra entidad fijada, no se sobrescribe ni autoriza.
        entidad.fijar(entidad_1)
        with pytest.raises(HTTPException) as exc:
            terminal_auth.revalidar_terminal(terminal)
        assert exc.value.status_code == 401
        assert _codigo(exc) == "TERMINAL_NO_AUTORIZADO"
        assert entidad.actual() == entidad_1
    finally:
        entidad.cerrar_contexto(token)


def test_peticion_con_sesion_atm_fija_entidad_antes_de_sql(tmp_path, monkeypatch):
    _, credencial, _, _ = _crear_registro_terminal(tmp_path, monkeypatch, entidad_id=2)
    entidad_2 = entidad.Entidad(2, "org_dos", True)
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1, "org_uno", True), entidad_2],
    )
    monkeypatch.setattr(terminal_auth.modulos, "exigir", lambda _: None)

    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    settings_jwt = Settings.model_construct(
        atm_jwt_private_key_pem=SecretStr(pem),
        atm_jwt_issuer="urn:test:atm",
        atm_jwt_audience="urn:test:ops",
    )
    monkeypatch.setattr(atm_session, "get_settings", lambda: settings_jwt)

    with entidad.en_entidad(entidad_2):
        token_jwt = atm_session.emitir_sesion_atm(
            AccesoATMValidado(
                7,
                301,
                "Titular",
                [
                    CuentaATM(
                        id_cuenta=501,
                        numero_cuenta_enmascarado="********0501",
                        tipo_cuenta="Ahorro",
                    )
                ],
                pin_version="2026-11-01T10:00:00.000000",
            )
        ).session_token

    entidades_observadas: list[int | None] = []

    @contextmanager
    def fake_connect():
        entidades_observadas.append(getattr(entidad.actual(), "id", None))
        conn = MagicMock()
        yield conn

    fake_engine = MagicMock()
    fake_engine.connect.side_effect = fake_connect
    monkeypatch.setattr(atm_session, "get_engine", lambda db: fake_engine)
    monkeypatch.setattr(
        atm_session.repository, "sesion_atm_revocada", lambda conn, jti: False
    )
    monkeypatch.setattr(
        atm_session.repository,
        "obtener_asignacion_pin_actual",
        lambda conn, id_tarjeta: {
            "tiene_pin_asignado": True,
            "estado_pin": "Activo",
            "intentos_fallidos": 0,
            "requiere_cambio": False,
            "fecha_asignacion": datetime(2026, 11, 1, 10, 0, 0),
        },
    )
    monkeypatch.setattr(
        atm_router.saldo_service,
        "consultar_saldo",
        lambda conn, sesion, terminal, entrada, ip: AtmSaldoResponse(
            id_transaccion=1,
            numero_comprobante="001",
            comision=Decimal("0.00"),
            saldo_contable=Decimal("10.00"),
            saldo_retenido=Decimal("0.00"),
            saldo_disponible=Decimal("10.00"),
            fecha_hora_sistema=datetime(2026, 11, 1, 10, 0, 0, tzinfo=UTC),
            fecha_consulta_saldo=datetime(2026, 11, 1, 10, 0, 0, tzinfo=UTC),
            es_reintento=False,
        ),
    )
    monkeypatch.setattr(atm_router, "get_engine", lambda db: fake_engine)

    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    app.include_router(atm_router.router, prefix="/api/v1")

    with TestClient(app, base_url="https://testserver") as cliente:
        resp = cliente.post(
            "/api/v1/atm/consulta-saldo",
            headers={
                "X-ATM-Credential": credencial.decode(),
                "Authorization": f"Bearer {token_jwt}",
            },
            json={"idCuenta": 501, "registroUnico": "ABC123456789"},
        )

    assert resp.status_code == 200, resp.text
    assert entidades_observadas == [2, 2, 2]


def test_auth_no_cae_a_organizacion_configuracion_en_otra_entidad(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value.first.return_value = SimpleNamespace(
        UsuarioID=5, RolesWorkOS="CAJERO"
    )
    motor = MagicMock()
    motor.begin.return_value.__enter__.return_value = conn
    monkeypatch.setattr(security_auth, "get_engine", lambda db: motor)
    settings = Settings.model_construct(
        workos_organization_id="org_default",
        e104_recuperar_correo=False,
    )
    monkeypatch.setattr(security_auth, "get_settings", lambda: settings)
    monkeypatch.setattr(
        politica_roles,
        "institucional",
        lambda: SimpleNamespace(
            activa=True, politica=None, permiso="aprobar_roles", recuperar_correo=False
        ),
    )

    with (
        entidad.en_entidad(entidad.Entidad(2, organizacion=None, activa=True)),
        pytest.raises(RuntimeError),
    ):
        security_auth._id_interno_db("user_1", "CAJERO")


def _configurar_jwt_atm(monkeypatch):
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    settings_jwt = Settings.model_construct(
        atm_jwt_private_key_pem=SecretStr(pem),
        atm_jwt_issuer="urn:test:atm",
        atm_jwt_audience="urn:test:ops",
    )
    monkeypatch.setattr(atm_session, "get_settings", lambda: settings_jwt)
    return clave


def _acceso_atm_prueba() -> AccesoATMValidado:
    return AccesoATMValidado(
        7,
        301,
        "Titular",
        [
            CuentaATM(
                id_cuenta=501,
                numero_cuenta_enmascarado="********0501",
                tipo_cuenta="Ahorro",
            )
        ],
        pin_version="2026-11-01T10:00:00.000000",
    )


def test_sesion_atm_claim_entidad_y_validaciones(monkeypatch):
    clave = _configurar_jwt_atm(monkeypatch)
    acceso = _acceso_atm_prueba()

    # Sin entidad en curso no se emite: nunca se asume la 1.
    assert entidad.actual() is None
    with pytest.raises(HTTPException) as sin_emitir:
        atm_session.emitir_sesion_atm(acceso)
    assert sin_emitir.value.status_code == 503

    # Con entidad 2 en curso al emitir, el claim es 2.
    with entidad.en_entidad(entidad.Entidad(2, "org_dos", True)):
        token_e2 = atm_session.emitir_sesion_atm(acceso).session_token
    assert atm_session.validar_jwt_atm(token_e2).entidad == 2

    ahora = int(datetime.now(UTC).timestamp())
    base_claims = {
        "iss": "urn:test:atm",
        "aud": "urn:test:ops",
        "iat": ahora,
        "exp": ahora + atm_session.DURACION_SESION_ATM,
        "jti": str(uuid.uuid4()),
        "scope": "atm",
        "idATM": 7,
        "idTarjeta": 301,
        "cuentas": [501],
        "cambioPinRequerido": False,
        "pinVersion": "2026-11-01T10:00:00.000000",
    }

    # Token sin claim entidad se rechaza.
    sin_entidad = jwt.encode(base_claims, clave, algorithm="RS256")
    with pytest.raises(HTTPException) as sin_claim:
        atm_session.validar_jwt_atm(sin_entidad)
    assert sin_claim.value.status_code == 401

    # Valores no enteros o <= 0 se rechazan como sesión inválida.
    for invalido in ("2", True, 1.5, None, 0, -1):
        invalido_jwt = jwt.encode(
            {**base_claims, "entidad": invalido}, clave, algorithm="RS256"
        )
        with pytest.raises(HTTPException) as exc:
            atm_session.validar_jwt_atm(invalido_jwt)
        assert exc.value.status_code == 401
        assert _codigo(exc) == "SESION_ATM_INVALIDA"

    # En autenticar_sesion_atm: entidad inactiva -> 401; registro no disponible -> 503.
    request = SimpleNamespace(
        scope={
            "scheme": "https",
            "headers": [(b"authorization", f"Bearer {token_e2}".encode())],
        }
    )
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1, "org_uno", True)],
    )
    with pytest.raises(HTTPException) as exc_inactiva:
        atm_session.autenticar_sesion_atm(cast(Request, request), None)
    assert exc_inactiva.value.status_code == 401
    assert _codigo(exc_inactiva) == "SESION_ATM_INVALIDA"

    def sin_registro():
        raise entidad.RegistroNoDisponible

    monkeypatch.setattr(entidad, "entidades_activas", sin_registro)
    with pytest.raises(HTTPException) as exc_503:
        atm_session.autenticar_sesion_atm(cast(Request, request), None)
    assert exc_503.value.status_code == 503
    assert _codigo(exc_503) == "SESION_ATM_NO_DISPONIBLE"


def test_terminal_entidad_1_con_sesion_entidad_2_rechazado(tmp_path, monkeypatch):
    _, credencial_e1, _, _ = _crear_registro_terminal(
        tmp_path, monkeypatch, entidad_id=1
    )
    entidad_1 = entidad.Entidad(1, "org_uno", True)
    entidad_2 = entidad.Entidad(2, "org_dos", True)
    monkeypatch.setattr(entidad, "entidades_activas", lambda: [entidad_1, entidad_2])
    monkeypatch.setattr(terminal_auth.modulos, "exigir", lambda _: None)

    _configurar_jwt_atm(monkeypatch)
    with entidad.en_entidad(entidad_2):
        token_e2 = atm_session.emitir_sesion_atm(_acceso_atm_prueba()).session_token

    entidades_observadas: list[int | None] = []

    @contextmanager
    def fake_connect():
        entidades_observadas.append(getattr(entidad.actual(), "id", None))
        yield MagicMock()

    fake_engine = MagicMock()
    fake_engine.connect.side_effect = fake_connect
    monkeypatch.setattr(atm_session, "get_engine", lambda db: fake_engine)
    monkeypatch.setattr(
        atm_session.repository, "sesion_atm_revocada", lambda conn, jti: False
    )
    monkeypatch.setattr(
        atm_session.repository,
        "obtener_asignacion_pin_actual",
        lambda conn, id_tarjeta: {
            "tiene_pin_asignado": True,
            "estado_pin": "Activo",
            "intentos_fallidos": 0,
            "requiere_cambio": False,
            "fecha_asignacion": datetime(2026, 11, 1, 10, 0, 0),
        },
    )

    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    app.include_router(atm_router.router, prefix="/api/v1")

    with TestClient(app, base_url="https://testserver") as cliente:
        resp = cliente.post(
            "/api/v1/atm/consulta-saldo",
            headers={
                "X-ATM-Credential": credencial_e1.decode(),
                "Authorization": f"Bearer {token_e2}",
            },
            json={"idCuenta": 501, "registroUnico": "ABC123456789"},
        )

    assert resp.status_code == 401, resp.text
    assert resp.json()["code"] == "TERMINAL_NO_AUTORIZADO"
    assert entidades_observadas == [2, 2]


def test_logout_atm_fija_entidad_del_token(monkeypatch):
    entidad_1 = entidad.Entidad(1, "org_uno", True)
    entidad_2 = entidad.Entidad(2, "org_dos", True)
    monkeypatch.setattr(entidad, "entidades_activas", lambda: [entidad_1, entidad_2])

    _configurar_jwt_atm(monkeypatch)
    with entidad.en_entidad(entidad_2):
        token_e2 = atm_session.emitir_sesion_atm(_acceso_atm_prueba()).session_token

    entidades_observadas: list[int | None] = []

    @contextmanager
    def fake_begin():
        entidades_observadas.append(getattr(entidad.actual(), "id", None))
        yield MagicMock()

    fake_engine = MagicMock()
    fake_engine.begin.side_effect = fake_begin
    monkeypatch.setattr(atm_session, "get_engine", lambda db: fake_engine)
    monkeypatch.setattr(
        atm_session.repository, "revocar_sesion_atm", lambda conn, jti, exp: None
    )

    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    app.include_router(atm_router.router, prefix="/api/v1")

    with TestClient(app, base_url="https://testserver") as cliente:
        resp = cliente.post(
            "/api/v1/atm/logout",
            headers={"Authorization": f"Bearer {token_e2}"},
        )

    assert resp.status_code == 204, resp.text
    assert entidades_observadas == [2]


def test_presentacion_publica_varias_entidades_y_registro_no_disponible(monkeypatch):
    settings = Settings.model_construct(
        cooperativa_db_server="servidor",
        cooperativa_db_name="CooperativaDB",
        cooperativa_nombre="Coop Configuracion",
        cooperativa_sitio_web="https://config.example.com",
    )
    monkeypatch.setattr(org_service, "get_settings", lambda: settings)

    @contextmanager
    def fake_connect():
        yield MagicMock()

    fake_engine = MagicMock()
    fake_engine.connect.side_effect = fake_connect
    monkeypatch.setattr(org_service, "get_engine", lambda db: fake_engine)

    # Con varias entidades activas y sin sesión, usa configuración y no otra entidad.
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1), entidad.Entidad(2)],
    )
    assert entidad.actual() is None
    presentacion = org_service.obtener_presentacion()
    assert presentacion.nombre == "Coop Configuracion"
    assert presentacion.sitio_web == "https://config.example.com"
    assert presentacion.origen == "ENTORNO"

    # Si el registro no está disponible, responde 503 INSTITUCION_NO_DISPONIBLE.
    def sin_registro():
        raise entidad.RegistroNoDisponible

    monkeypatch.setattr(entidad, "entidades_activas", sin_registro)
    with pytest.raises(HTTPException) as exc:
        org_service.obtener_presentacion()
    assert exc.value.status_code == 503
    assert _codigo(exc) == "INSTITUCION_NO_DISPONIBLE"


def test_credencial_sin_entidad_se_rechaza_con_varias_activas(tmp_path, monkeypatch):
    _, credencial, _, _ = _crear_registro_terminal(tmp_path, monkeypatch)
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [entidad.Entidad(1), entidad.Entidad(2)],
    )
    with pytest.raises(HTTPException) as exc:
        terminal_auth.autenticar_credencial(credencial)
    assert _codigo(exc) == "TERMINAL_NO_AUTORIZADO"


def test_herramienta_de_credenciales_separa_por_entidad_y_la_conserva(tmp_path):
    ruta = tmp_path / "registro.json"
    vence = datetime.now(UTC) + timedelta(days=1)

    def operar(accion: str, numero: int, ent: int | None = None) -> None:
        actualizar_registro(
            ruta,
            accion,
            codigo="ATM00001",
            usuario=1,
            vence=vence,
            entrega=tmp_path / f"entrega{numero}",
            entidad=ent,
        )

    operar("issue", 1)
    operar("issue", 2, 2)
    with pytest.raises(ValueError):
        operar("rotate", 3)
    operar("rotate", 4, 2)
    registros = terminal_auth.validar_registro(ruta.read_bytes()).values()
    assert sorted(r.entidad or 1 for r in registros) == [1, 2, 2]
