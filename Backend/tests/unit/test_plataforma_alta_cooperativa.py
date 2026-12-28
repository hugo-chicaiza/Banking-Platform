"""Pruebas unitarias del alta completa de cooperativa (siembra y primer admin)."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad as entidad_actual
from app.core.security import plataforma
from app.core.security.audit import EventoAuditoria
from app.main import app
from app.modules.auth import agencias as multiagencia
from app.modules.auth import repository as auth_repository
from app.modules.auth import service as auth_service
from app.modules.plataforma import repository, service
from tests.sesion import simular_sesion, usuario_con_roles

URL = "/api/v1/plataforma/entidades"
CEDULA_VALIDA = "1710034065"
PRIMER_ADMIN = {
    "username": "admin.coop",
    "nombres": "Ana",
    "apellidos": "Prueba",
    "email": "admin.coop@ejemplo.invalid",
    "cedula": CEDULA_VALIDA,
}


class BasePlataforma:
    """Dobles en memoria para Organizacion.Entidad, Matriz y usuarios por entidad."""

    def __init__(self) -> None:
        self.entidades: dict[int, dict[str, object]] = {
            1: {
                "IdEntidad": 1,
                "Nombre": None,
                "RUC": None,
                "Estado": "A",
                "IdOrganizacionWorkOS": "org_principal",
                "Referencia": "ref-1",
            },
            2: {
                "IdEntidad": 2,
                "Nombre": "Cooperativa Dos",
                "RUC": "1790000000001",
                "Estado": "I",
                "IdOrganizacionWorkOS": "org_coop_2",
                "Referencia": "ref-2",
            },
        }
        self.matrices: dict[int, str] = {2: "001"}
        self.usuarios: dict[int, list[dict[str, object]]] = {}
        self.asignaciones: list[tuple[int, int, str]] = []
        self._seq_usuario = 10

    def obtener(
        self, _conn: object, id_entidad: int, *, bloquear: bool = False
    ) -> dict[str, object] | None:
        fila = self.entidades.get(id_entidad)
        return dict(fila) if fila is not None else None

    def matriz_activa(self, _conn: object) -> str | None:
        actual = entidad_actual.actual()
        if actual is None:
            return None
        return self.matrices.get(actual.id)

    def primer_administrador_id(self, _conn: object) -> int | None:
        actual = entidad_actual.actual()
        if actual is None:
            return None
        for fila in self.usuarios.get(actual.id, []):
            roles = str(fila.get("RolesWorkOS") or "").split(",")
            if "ADMIN" in roles and fila.get("KeyUsuario") != "sys":
                return int(fila["UsuarioID"])  # type: ignore[arg-type]
        return None

    def existe_duplicado(
        self,
        _conn: object,
        *,
        username: str | None,
        email: str | None,
        cedula: str | None,
        excluir_id: int | None = None,
    ) -> bool:
        actual = entidad_actual.actual()
        if actual is None:
            return False
        for fila in self.usuarios.get(actual.id, []):
            if excluir_id is not None and fila["UsuarioID"] == excluir_id:
                continue
            if (
                fila["NombreUsuario"] == username
                or fila["Email"] == email
                or fila["Cedula"] == cedula
            ):
                return True
        return False

    def insertar_usuario(
        self,
        _conn: object,
        *,
        username: str,
        nombres: str,
        apellidos: str,
        email: str,
        cedula: str,
        agencia_id: int,
        rol: str,
    ) -> int:
        actual = entidad_actual.actual()
        assert actual is not None
        self._seq_usuario += 1
        uid = self._seq_usuario
        self.usuarios.setdefault(actual.id, []).append(
            {
                "UsuarioID": uid,
                "NombreUsuario": username,
                "Nombres": nombres,
                "Apellidos": apellidos,
                "Email": email,
                "Estado": "Invitado",
                "FechaCreacion": datetime.now(UTC),
                "UltimoAcceso": None,
                "Cedula": cedula,
                "AgenciaID": agencia_id,
                "KeyUsuario": None,
                "RolesWorkOS": rol,
            }
        )
        return uid

    def obtener_usuario(
        self, _conn: object, id_usuario: int, bloquear: bool = False
    ) -> dict[str, object] | None:
        actual = entidad_actual.actual()
        if actual is None:
            return None
        for fila in self.usuarios.get(actual.id, []):
            if fila["UsuarioID"] == id_usuario:
                return dict(fila)
        return None


class WorkOSInvitaciones:
    """Doble de WorkOS que registra organización de cada invitación y usuario."""

    def __init__(self) -> None:
        self.invitaciones: list[SimpleNamespace] = []
        self.revocadas: list[str] = []
        self.fallar_al_invitar = False

    def list_invitations(
        self, *, email: str, organization_id: str
    ) -> list[SimpleNamespace]:
        return [
            inv
            for inv in self.invitaciones
            if inv.email == email
            and inv.organization_id == organization_id
            and inv.state == "pending"
        ]

    def send_invitation(
        self,
        *,
        email: str,
        organization_id: str,
        role_slug: str,
        inviter_user_id: str | None = None,
    ) -> SimpleNamespace:
        if self.fallar_al_invitar:
            raise SQLAlchemyError("fallo simulado")
        inv = SimpleNamespace(
            id=f"inv_{len(self.invitaciones) + 1}",
            email=email,
            organization_id=organization_id,
            role_slug=role_slug,
            inviter_user_id=inviter_user_id,
            state="pending",
        )
        self.invitaciones.append(inv)
        return inv

    def revoke_invitation(self, id_invitacion: str) -> None:
        self.revocadas.append(id_invitacion)
        for inv in self.invitaciones:
            if inv.id == id_invitacion:
                inv.state = "revoked"

    def list_users(self, *, email: str, limit: int = 1) -> list[SimpleNamespace]:
        return []


@dataclass
class Entorno:
    base: BasePlataforma
    workos: WorkOSInvitaciones
    siembras: list[int]
    eventos: list[EventoAuditoria]


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch) -> Entorno:
    base = BasePlataforma()
    workos = WorkOSInvitaciones()
    siembras: list[int] = []
    eventos: list[EventoAuditoria] = []

    monkeypatch.setattr(repository, "obtener", base.obtener)
    monkeypatch.setattr(repository, "matriz_activa", base.matriz_activa)
    monkeypatch.setattr(
        repository, "primer_administrador_id", base.primer_administrador_id
    )
    monkeypatch.setattr(auth_repository, "existe_duplicado", base.existe_duplicado)
    monkeypatch.setattr(auth_repository, "insertar_usuario", base.insertar_usuario)
    monkeypatch.setattr(auth_repository, "obtener_usuario", base.obtener_usuario)
    monkeypatch.setattr(auth_repository, "bloqueo_vigente", lambda _conn, _id: None)
    monkeypatch.setattr(auth_service, "_validar_agencia", lambda _conn, _ag: None)
    monkeypatch.setattr(
        multiagencia,
        "inicializar",
        lambda _conn, uid, ids, _principal, _actor: base.asignaciones.extend(
            (entidad_actual.id_actual(), uid, ag) for ag in ids
        ),
    )

    @contextmanager
    def tx():
        yield MagicMock()

    monkeypatch.setattr(service, "_transaccion", tx)
    monkeypatch.setattr(service, "_transaccion_entidad_seguridad", tx)
    monkeypatch.setattr(service, "_conexion_entidad_cooperativa", tx)
    monkeypatch.setattr(service, "registrar", lambda ev: eventos.append(ev))
    monkeypatch.setattr(
        auth_service,
        "get_workos",
        lambda: SimpleNamespace(user_management=workos),
    )
    monkeypatch.setattr(
        service, "sembrar_entidad", lambda id_entidad: siembras.append(id_entidad)
    )

    return Entorno(base=base, workos=workos, siembras=siembras, eventos=eventos)


@pytest.fixture
def cliente() -> Iterator[TestClient]:
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def concedido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)


def test_usuario_cooperativa_es_rechazado_403(
    cliente: TestClient, entorno: Entorno
) -> None:
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert respuesta.status_code == 403
    assert entorno.siembras == []


def test_rechaza_entidad_principal_inexistente_y_sin_organizacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.base.entidades[3] = {
        "IdEntidad": 3,
        "Nombre": "Cooperativa Tres",
        "RUC": "1790000000002",
        "Estado": "I",
        "IdOrganizacionWorkOS": None,
        "Referencia": "ref-3",
    }

    r_principal = cliente.post(f"{URL}/1/inicializacion", json=PRIMER_ADMIN)
    assert r_principal.status_code == 409
    assert r_principal.json()["code"] == "ENTIDAD_PRINCIPAL"

    r_inexistente = cliente.post(f"{URL}/99/inicializacion", json=PRIMER_ADMIN)
    assert r_inexistente.status_code == 404
    assert r_inexistente.json()["code"] == "ENTIDAD_NO_ENCONTRADA"

    r_sin_org = cliente.post(f"{URL}/3/inicializacion", json=PRIMER_ADMIN)
    assert r_sin_org.status_code == 409
    assert r_sin_org.json()["code"] == "ORGANIZACION_PENDIENTE"
    assert entorno.siembras == []


def test_alta_completa_siembra_invita_en_su_organizacion_y_audita(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos
    eventos = entorno.eventos

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["sembrada"] is True
    assert cuerpo["entidad"]["idEntidad"] == 2
    assert cuerpo["entidad"]["estado"] == "I"
    assert cuerpo["administrador"]["username"] == "admin.coop"
    assert cuerpo["administrador"]["rol"] == "ADMIN"
    assert cuerpo["administrador"]["idAgencia"] == "001"
    assert cuerpo["administrador"]["estado"] == "Invitado"
    assert cuerpo["administrador"]["estadoInvitacion"] == "pending"

    assert entorno.siembras == [2]
    assert len(base.usuarios[2]) == 1
    assert 1 not in base.usuarios
    assert base.asignaciones == [(2, base.usuarios[2][0]["UsuarioID"], "001")]

    assert len(workos.invitaciones) == 1
    inv = workos.invitaciones[0]
    assert inv.organization_id == "org_coop_2"
    assert inv.email == "admin.coop@ejemplo.invalid"
    assert inv.role_slug == "org-admin"
    assert inv.inviter_user_id is None

    assert [(e.accion, e.resultado) for e in eventos] == [
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Exitoso"),
        ("PLATAFORMA_PRIMER_ADMIN_CREADO", "Exitoso"),
    ]


def test_reintento_completo_no_duplica_usuario_ni_invitacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos

    primera = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    segunda = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)

    assert primera.status_code == 200
    assert segunda.status_code == 200
    assert len(base.usuarios[2]) == 1
    assert len(workos.invitaciones) == 1
    assert (
        primera.json()["administrador"]["idUsuario"]
        == segunda.json()["administrador"]["idUsuario"]
    )


def test_reintento_tras_fallo_de_siembra(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eventos = entorno.eventos
    siembras = entorno.siembras

    def sembrar_fallando(_id_entidad: int) -> None:
        raise SQLAlchemyError("sin conexion")

    monkeypatch.setattr(service, "sembrar_entidad", sembrar_fallando)
    fallo = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert fallo.status_code == 503
    assert fallo.json()["code"] == "SIEMBRA_NO_DISPONIBLE"
    assert [(e.accion, e.resultado) for e in eventos] == [
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Fallido")
    ]

    monkeypatch.setattr(
        service, "sembrar_entidad", lambda id_entidad: siembras.append(id_entidad)
    )
    exito = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert exito.status_code == 200
    assert siembras == [2]


def test_reintento_cuando_usuario_sql_ya_existe_sin_invitacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos

    with entidad_actual.en_entidad(entidad_actual.Entidad(2, "org_coop_2", False)):
        base.insertar_usuario(
            None,
            username="admin.coop",
            nombres="Ana",
            apellidos="Prueba",
            email="admin.coop@ejemplo.invalid",
            cedula=CEDULA_VALIDA,
            agencia_id=1,
            rol="ADMIN",
        )

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert respuesta.status_code == 200
    assert len(base.usuarios[2]) == 1
    assert len(workos.invitaciones) == 1
    assert workos.invitaciones[0].organization_id == "org_coop_2"


def test_reintento_cuando_invitacion_ya_existia_sin_usuario_sql(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos
    workos.send_invitation(
        email="admin.coop@ejemplo.invalid",
        organization_id="org_coop_2",
        role_slug="org-admin",
    )

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert respuesta.status_code == 200
    assert len(base.usuarios[2]) == 1
    assert len(workos.invitaciones) == 1


def test_rechaza_segundo_admin_distinto_en_la_entidad(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN).status_code == 200
    otro = PRIMER_ADMIN | {
        "username": "otro.admin",
        "email": "otro.admin@ejemplo.invalid",
    }
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=otro)
    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "PRIMER_ADMIN_YA_EXISTE"
