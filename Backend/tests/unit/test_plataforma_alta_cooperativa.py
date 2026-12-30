"""Pruebas unitarias del alta completa de cooperativa (siembra y primer admin)."""

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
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
from app.integrations import workos_client
from app.main import app
from app.modules.auth import agencias_repository, aprobacion_alta
from app.modules.auth import repository as auth_repository
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import UsuarioCreate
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
SEGUNDO = {
    "username": "segunda.admin",
    "nombres": "Berta",
    "apellidos": "Prueba",
    "email": "segunda.admin@ejemplo.invalid",
    "cedula": "0926687856",  # dato-sintetico
}


def par(
    primero: dict[str, str], segundo: dict[str, str] = SEGUNDO
) -> dict[str, object]:
    return {"administradores": [primero, segundo]}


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
        # (entidad en curso, usuario, agencia, autor, agencia del autor)
        self.asignaciones: list[tuple[int, int, str, int, str | None]] = []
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

    def administradores(
        self,
        _conn: object,
        *,
        habilitado: bool = False,
        vinculados: object = (),
    ) -> list[int]:
        ids = []
        for fila in self.usuarios.get(entidad_actual.id_actual(), []):
            roles = str(fila.get("RolesWorkOS") or "").split(",")
            if fila.get("KeyUsuario") == "sys":
                continue
            if "ADMIN" not in roles and fila.get("KeyUsuario") not in vinculados:  # type: ignore[operator]
                continue
            if habilitado and fila["Estado"] not in ("Invitado", "Activo"):
                continue
            ids.append(int(fila["UsuarioID"]))  # type: ignore[call-overload]
        return ids

    def usuarios_por_identidad(
        self, _conn: object, *, username: str, email: str, cedula: str
    ) -> list[int]:
        return [
            int(f["UsuarioID"])  # type: ignore[call-overload]
            for f in self.usuarios.get(entidad_actual.id_actual(), [])
            if f["NombreUsuario"] == username
            or f["Email"] == email
            or f["Cedula"] == cedula
        ]

    def administradores_sin_vinculo(self, _conn: object) -> list[tuple[int, str, str]]:
        habilitados = self.administradores(_conn, habilitado=True)
        return [
            (int(f["UsuarioID"]), str(f["NombreUsuario"]), str(f["Email"]))  # type: ignore[call-overload]
            for f in self.usuarios.get(entidad_actual.id_actual(), [])
            if f["UsuarioID"] in habilitados and f["KeyUsuario"] is None
        ]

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

    def guardar_asignacion(
        self, _conn: object, usuario: int, agencia: str, _activa: bool, actor: int
    ) -> None:
        entidad = entidad_actual.id_actual()
        # Como las claves foraneas compuestas: el autor es de la misma entidad
        assert any(f["UsuarioID"] == actor for f in self.usuarios.get(entidad, []))
        self.asignaciones.append((entidad, usuario, agencia, actor, None))

    def historico(self, _conn: object, *args: object) -> None:
        entidad = entidad_actual.id_actual()
        usuario, _accion, agencia, _ant, _nueva, actor, agencia_actor = args
        assert any(f["UsuarioID"] == actor for f in self.usuarios.get(entidad, []))
        assert agencia_actor is None
        assert (entidad, usuario, agencia, actor, None) in self.asignaciones


class WorkOSInvitaciones:
    """Doble de WorkOS que registra organización de cada invitación y usuario."""

    def __init__(self) -> None:
        self.invitaciones: list[SimpleNamespace] = []
        self.revocadas: list[str] = []
        self.fallar_al_invitar = False
        self.conocidos: dict[str, str] = {}
        self.miembros: set[str] = set()
        self.estado_miembro = "active"
        self.rol_miembro = "org-admin"
        self.correo_verificado = True
        self.roles_asignados: list[tuple[str, str]] = []

    def pendientes(self) -> list[SimpleNamespace]:
        return [inv for inv in self.invitaciones if inv.state == "pending"]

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
        if email not in self.conocidos:
            return []
        return [
            SimpleNamespace(
                id=self.conocidos[email], email_verified=self.correo_verificado
            )
        ]

    def list_organization_memberships(
        self, *, user_id: str | None = None, **_filtros: object
    ) -> list[SimpleNamespace]:
        if user_id is None:
            return [
                SimpleNamespace(user_id=u, roles=None, role={"slug": self.rol_miembro})
                for u in sorted(self.miembros)
            ]
        if user_id not in self.miembros:
            return []
        return [
            SimpleNamespace(
                id=f"om_{user_id}",
                status=self.estado_miembro,
                roles=None,
                role={"slug": self.rol_miembro},
            )
        ]

    def update_organization_membership(
        self, *, organization_membership_id: str, role_slug: str
    ) -> None:
        self.roles_asignados.append((organization_membership_id, role_slug))


@dataclass
class Entorno:
    base: BasePlataforma
    workos: WorkOSInvitaciones
    siembras: list[tuple[int, int | None]]
    eventos: list[EventoAuditoria]
    # Constancias escritas en la entidad destino, dentro de la transacción
    constancias: list[tuple[int, EventoAuditoria]]
    # (tipo, objetivo) -> solicitudes sin terminar: [(IdSolicitud, Estado)]
    abiertas: dict[tuple[str, str], list[tuple[int, str]]]
    canceladas: list[tuple[int, str]]


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch) -> Entorno:
    base = BasePlataforma()
    workos = WorkOSInvitaciones()
    siembras: list[tuple[int, int | None]] = []
    eventos: list[EventoAuditoria] = []

    monkeypatch.setattr(repository, "obtener", base.obtener)
    monkeypatch.setattr(repository, "matriz_activa", base.matriz_activa)
    monkeypatch.setattr(repository, "administradores", base.administradores)
    monkeypatch.setattr(
        repository, "administradores_sin_vinculo", base.administradores_sin_vinculo
    )
    constancias: list[tuple[int, EventoAuditoria]] = []
    abiertas: dict[tuple[str, str], list[tuple[int, str]]] = {}
    canceladas: list[tuple[int, str]] = []
    monkeypatch.setattr(
        service.Servicio,
        "cancelar_en",
        lambda _c, id_, org, *_: canceladas.append((id_, org)),
    )
    monkeypatch.setattr(
        service,
        "registrar_en_transaccion",
        lambda _c, e: constancias.append((entidad_actual.id_actual(), e)),
    )
    monkeypatch.setattr(
        repository,
        "solicitudes_abiertas",
        lambda _c, _org, tipo, objetivo: abiertas.get((tipo, objetivo), []),
    )
    monkeypatch.setattr(
        repository, "usuarios_por_identidad", base.usuarios_por_identidad
    )
    monkeypatch.setattr(auth_repository, "existe_duplicado", base.existe_duplicado)
    monkeypatch.setattr(auth_repository, "insertar_usuario", base.insertar_usuario)
    monkeypatch.setattr(auth_repository, "obtener_usuario", base.obtener_usuario)
    monkeypatch.setattr(auth_repository, "bloqueo_vigente", lambda _conn, _id: None)
    monkeypatch.setattr(auth_service, "_validar_agencia", lambda _conn, _ag: None)
    monkeypatch.setattr(
        agencias_repository, "guardar_asignacion", base.guardar_asignacion
    )
    monkeypatch.setattr(agencias_repository, "historico", base.historico)
    monkeypatch.setattr(
        auth_repository, "bloquear_cambios_administrativos", lambda _conn: True
    )

    @contextmanager
    def tx():
        yield MagicMock()

    monkeypatch.setattr(service, "_transaccion", tx)
    monkeypatch.setattr(service, "_transaccion_entidad_seguridad", tx)
    monkeypatch.setattr(service, "_conexion_entidad_cooperativa", tx)

    def registrar(evento: EventoAuditoria) -> None:
        # La auditoría va en la entidad de quien pide, nunca en la de destino
        assert entidad_actual.id_actual() == 1
        eventos.append(evento)

    monkeypatch.setattr(service, "registrar", registrar)
    monkeypatch.setattr(auth_repository, "vinculado_a_otro", lambda *_: False)

    def vincular(_conn: object, id_usuario: int, id_workos: str) -> bool:
        for fila in base.usuarios[entidad_actual.id_actual()]:
            if fila["UsuarioID"] == id_usuario:
                fila["KeyUsuario"] = id_workos
                return True
        return False

    monkeypatch.setattr(auth_repository, "vincular_por_id", vincular)

    def corregir(_conn: object, id_usuario: int, **datos: str) -> None:
        for fila in base.usuarios[entidad_actual.id_actual()]:
            if fila["UsuarioID"] == id_usuario and fila["KeyUsuario"] is None:
                fila.update(
                    NombreUsuario=datos["username"],
                    Nombres=datos["nombres"],
                    Apellidos=datos["apellidos"],
                    Email=datos["email"],
                    Cedula=datos["cedula"],
                )

    monkeypatch.setattr(repository, "corregir_administrador_sin_vinculo", corregir)
    monkeypatch.setattr(
        auth_service,
        "get_workos",
        lambda: SimpleNamespace(user_management=workos),
    )

    def sembrar(id_entidad: int, *, id_usuario: int | None = None) -> None:
        # Como la siembra real, el usuario tiene que existir ya en la entidad
        if id_usuario is not None:
            ids = [f["UsuarioID"] for f in base.usuarios.get(id_entidad, [])]
            assert id_usuario in ids
        siembras.append((id_entidad, id_usuario))

    monkeypatch.setattr(service, "sembrar_entidad", sembrar)

    return Entorno(
        base=base,
        workos=workos,
        siembras=siembras,
        eventos=eventos,
        constancias=constancias,
        abiertas=abiertas,
        canceladas=canceladas,
    )


@pytest.fixture
def cliente() -> Iterator[TestClient]:
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def concedido(monkeypatch: pytest.MonkeyPatch) -> None:
    solicitante = usuario_con_roles("ADMIN").interno()
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == solicitante)


def test_usuario_cooperativa_es_rechazado_403(
    cliente: TestClient, entorno: Entorno
) -> None:
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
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

    r_principal = cliente.post(f"{URL}/1/inicializacion", json=par(PRIMER_ADMIN))
    assert r_principal.status_code == 409
    assert r_principal.json()["code"] == "ENTIDAD_PRINCIPAL"

    r_inexistente = cliente.post(f"{URL}/99/inicializacion", json=par(PRIMER_ADMIN))
    assert r_inexistente.status_code == 404
    assert r_inexistente.json()["code"] == "ENTIDAD_NO_ENCONTRADA"

    r_sin_org = cliente.post(f"{URL}/3/inicializacion", json=par(PRIMER_ADMIN))
    assert r_sin_org.status_code == 409
    assert r_sin_org.json()["code"] == "ORGANIZACION_PENDIENTE"
    assert entorno.siembras == []


def test_alta_completa_siembra_invita_en_su_organizacion_y_audita(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos
    eventos = entorno.eventos

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["sembrada"] is True
    assert cuerpo["entidad"]["idEntidad"] == 2
    assert cuerpo["entidad"]["estado"] == "I"
    assert cuerpo["administradores"][0]["username"] == "admin.coop"
    assert cuerpo["administradores"][0]["rol"] == "ADMIN"
    assert cuerpo["administradores"][0]["idAgencia"] == "001"
    assert cuerpo["administradores"][0]["estado"] == "Invitado"
    assert cuerpo["administradores"][0]["estadoInvitacion"] == "pending"

    uid = base.usuarios[2][0]["UsuarioID"]
    assert entorno.siembras == [(2, None), (2, uid)]
    otro = base.usuarios[2][1]["UsuarioID"]
    assert len(base.usuarios[2]) == 2
    assert 1 not in base.usuarios
    # El solicitante es de otra entidad: el autor es el propio administrador nuevo
    assert base.asignaciones == [
        (2, uid, "001", uid, None),
        (2, otro, "001", otro, None),
    ]

    assert [i.email for i in workos.invitaciones] == [
        PRIMER_ADMIN["email"],
        SEGUNDO["email"],
    ]
    inv = workos.invitaciones[0]
    assert inv.organization_id == "org_coop_2"
    assert inv.email == "admin.coop@ejemplo.invalid"
    assert inv.role_slug == "org-admin"
    assert inv.inviter_user_id is None

    assert [(e.accion, e.resultado) for e in eventos] == [
        ("PLATAFORMA_PRIMER_ADMIN_CREADO", "Exitoso"),
        ("PLATAFORMA_PRIMER_ADMIN_CREADO", "Exitoso"),
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Exitoso"),
    ]


def test_reintento_completo_no_duplica_usuario_ni_invitacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    base = entorno.base
    workos = entorno.workos

    primera = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    segunda = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert primera.status_code == 200
    assert segunda.status_code == 200
    assert len(base.usuarios[2]) == 2
    assert len(workos.pendientes()) == 2
    assert (
        primera.json()["administradores"][0]["idUsuario"]
        == segunda.json()["administradores"][0]["idUsuario"]
    )


def test_reintento_tras_fallo_de_siembra(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bueno = service.sembrar_entidad

    def sembrar_fallando(_id: int, *, id_usuario: int | None = None) -> None:
        raise SQLAlchemyError("sin conexion")

    monkeypatch.setattr(service, "sembrar_entidad", sembrar_fallando)
    fallo = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert fallo.status_code == 503
    assert fallo.json()["code"] == "SIEMBRA_NO_DISPONIBLE"
    assert [(e.accion, e.resultado) for e in entorno.eventos] == [
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Fallido")
    ]
    assert entorno.base.usuarios == {}

    monkeypatch.setattr(service, "sembrar_entidad", bueno)
    exito = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert exito.status_code == 200


def test_reintento_tras_fallo_de_la_invitacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.fallar_al_invitar = True
    fallo = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert fallo.status_code == 503
    assert len(entorno.base.usuarios[2]) == 2

    entorno.workos.fallar_al_invitar = False
    exito = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert exito.status_code == 200, exito.text
    assert len(entorno.base.usuarios[2]) == 2
    assert len(entorno.workos.invitaciones) == 2
    creados = [
        e for e in entorno.eventos if e.accion == "PLATAFORMA_PRIMER_ADMIN_CREADO"
    ]
    assert [e.resultado for e in creados] == ["Exitoso", "Exitoso", "Fallido"]


def test_quien_ya_esta_en_workos_sin_ser_miembro_tambien_se_invita(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_de_otra"
    for _ in range(2):
        respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
        assert respuesta.status_code == 200, respuesta.text
    assert len(entorno.workos.pendientes()) == 2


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

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert respuesta.status_code == 200
    assert len(base.usuarios[2]) == 2
    assert len(workos.invitaciones) == 2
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

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert respuesta.status_code == 200
    assert len(base.usuarios[2]) == 2
    assert len(workos.pendientes()) == 2


def test_quien_ya_es_miembro_se_vincula_sin_invitar(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_miembro"
    entorno.workos.miembros.add("user_miembro")

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["administradores"][0]["vinculado"] is True
    assert entorno.base.usuarios[2][0]["KeyUsuario"] == "user_miembro"
    assert [i.email for i in entorno.workos.invitaciones] == [SEGUNDO["email"]]


def test_entidad_activa_se_rechaza_sin_sembrar_ni_crear(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.base.entidades[2]["Estado"] = "A"
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))
    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "ENTIDAD_YA_ACTIVA"
    assert entorno.siembras == []
    assert entorno.base.usuarios == {}
    assert entorno.workos.invitaciones == []


OTRO = PRIMER_ADMIN | {
    "username": "otro.admin",
    "email": "otro.admin@ejemplo.invalid",
}


def test_datos_mal_escritos_se_corrigen_si_nunca_ingreso(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert (
        cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN)).status_code
        == 200
    )

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(OTRO))

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["administradores"][0]["email"] == OTRO["email"]
    assert len(entorno.base.usuarios[2]) == 2
    assert [i.email for i in entorno.workos.pendientes()] == [
        OTRO["email"],
        SEGUNDO["email"],
    ]
    corregido = [
        e for e in entorno.eventos if e.accion == "PLATAFORMA_PRIMER_ADMIN_CREADO"
    ][-1]
    assert corregido.cambios is not None
    assert corregido.cambios["despues"]["camposCorregidos"] == ["username", "email"]


def test_no_se_corrige_el_correo_de_una_invitacion_ya_aceptada(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert (
        cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN)).status_code
        == 200
    )
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_aceptado"
    entorno.workos.miembros.add("user_aceptado")

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(OTRO))

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "PRIMER_ADMIN_YA_ACEPTO"
    assert entorno.base.usuarios[2][0]["Email"] == PRIMER_ADMIN["email"]


def test_rechaza_segundo_admin_distinto_de_quien_ya_ingreso(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert (
        cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN)).status_code
        == 200
    )
    entorno.base.usuarios[2][0]["KeyUsuario"] = "user_admin"
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(OTRO))
    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "PRIMER_ADMIN_YA_EXISTE"


@pytest.mark.parametrize(
    "estado,verificado,codigo",
    [
        ("inactive", True, "ADMIN_INACTIVO_EN_WORKOS"),
        ("active", False, "EMAIL_SIN_VERIFICAR"),
    ],
)
def test_miembro_que_no_puede_entrar_no_da_200(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    estado: str,
    verificado: bool,
    codigo: str,
) -> None:
    workos = entorno.workos
    workos.conocidos[PRIMER_ADMIN["email"]] = "user_miembro"
    workos.miembros.add("user_miembro")
    workos.estado_miembro = estado
    workos.correo_verificado = verificado

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == codigo
    assert entorno.base.usuarios[2][0]["KeyUsuario"] is None


def test_miembro_sin_rol_admin_lo_recibe(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    workos = entorno.workos
    workos.conocidos[PRIMER_ADMIN["email"]] = "user_miembro"
    workos.miembros.add("user_miembro")
    workos.rol_miembro = "org-cajero"

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert respuesta.status_code == 200, respuesta.text
    assert workos.roles_asignados == [("om_user_miembro", "org-admin")]


def test_invitacion_pendiente_con_otro_rol_se_reemplaza(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    vieja = entorno.workos.send_invitation(
        email=PRIMER_ADMIN["email"],
        organization_id="org_coop_2",
        role_slug="org-cajero",
    )

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert respuesta.status_code == 200, respuesta.text
    assert vieja.state == "revoked"
    assert [i.role_slug for i in entorno.workos.pendientes()] == [
        "org-admin",
        "org-admin",
    ]


# --- Dos administradores ---------------------------------------------------------


def _agregar(cliente: TestClient, persona: dict[str, str], entidad: int = 2):
    return cliente.post(f"{URL}/{entidad}/administradores", json=persona)


TERCERA = {
    "username": "tercera.admin",
    "nombres": "Carla",
    "apellidos": "Prueba",
    "email": "tercera.admin@ejemplo.invalid",
    "cedula": "1104680135",  # dato-sintetico
}


def _con_uno(entorno: Entorno, *, estado: str = "A") -> None:
    """Entidad que ya opera con un solo administrador que ingresó."""
    entorno.base.entidades[2]["Estado"] = estado
    with entidad_actual.en_entidad(entidad_actual.Entidad(2, "org_coop_2")):
        entorno.base.insertar_usuario(
            None,
            username=PRIMER_ADMIN["username"],
            nombres="Ana",
            apellidos="Prueba",
            email=PRIMER_ADMIN["email"],
            cedula=PRIMER_ADMIN["cedula"],
            agencia_id=1,
            rol="ADMIN",
        )
    fila = entorno.base.usuarios[2][0]
    fila.update(KeyUsuario="user_a", Estado="Activo")
    entorno.workos.miembros.add("user_a")


@pytest.mark.parametrize("campo", ["username", "email", "cedula"])
def test_el_alta_exige_dos_personas_distintas(
    cliente: TestClient, entorno: Entorno, concedido: None, campo: str
) -> None:
    repetida = SEGUNDO | {campo: PRIMER_ADMIN[campo].upper()}

    r = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN, repetida))

    assert r.status_code == 400
    assert entorno.base.usuarios == {}
    assert entorno.siembras == []


def test_el_alta_con_una_sola_persona_se_rechaza(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    for cuerpo in (PRIMER_ADMIN, {"administradores": [PRIMER_ADMIN]}):
        r = cliente.post(f"{URL}/2/inicializacion", json=cuerpo)
        assert r.status_code == 400
    assert entorno.base.usuarios == {}


def test_reintento_cuando_solo_quedo_el_primero(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    _con_uno(entorno, estado="I")

    r = cliente.post(f"{URL}/2/inicializacion", json=par(PRIMER_ADMIN))

    assert r.status_code == 200, r.text
    assert [f["NombreUsuario"] for f in entorno.base.usuarios[2]] == [
        PRIMER_ADMIN["username"],
        SEGUNDO["username"],
    ]


@pytest.mark.parametrize("estado", ["A", "I"])
def test_la_plataforma_agrega_administradores_aunque_ya_haya_dos(
    cliente: TestClient, entorno: Entorno, concedido: None, estado: str
) -> None:
    _con_uno(entorno, estado=estado)
    antes = cliente.get(f"{URL}/2/administradores")
    assert antes.json() == {"vigentes": 1, "requeridos": 2, "sinIngresar": []}

    r = _agregar(cliente, SEGUNDO)

    assert r.status_code == 200, r.text
    assert r.json()["vigentes"] == 2
    assert entorno.siembras == []
    concesion = entorno.eventos[-1]
    assert concesion.accion == "PLATAFORMA_PRIMER_ADMIN_CREADO"
    assert concesion.id_registro == "2"
    assert concesion.usuario is not None
    assert concesion.cambios == {
        "despues": {"idUsuario": r.json()["administrador"]["idUsuario"], "rol": "ADMIN"}
    }

    tercero = _agregar(cliente, TERCERA)
    assert tercero.status_code == 200, tercero.text
    assert tercero.json()["vigentes"] == 3
    assert len(entorno.base.usuarios[2]) == 3


def test_reenviar_la_invitacion_pendiente_no_concede_de_nuevo(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    _con_uno(entorno)
    assert _agregar(cliente, SEGUNDO).status_code == 200
    eventos = len(entorno.eventos)

    r = _agregar(cliente, SEGUNDO)

    assert r.status_code == 200, r.text
    assert len(entorno.workos.pendientes()) == 1
    assert len(entorno.eventos) == eventos


def test_los_administradores_de_otra_entidad_no_cuentan(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    with entidad_actual.en_entidad(entidad_actual.Entidad(3, "org_3")):
        for n in ("x", "y"):
            entorno.base.insertar_usuario(
                None,
                username=n,
                nombres=n,
                apellidos=n,
                email=f"{n}@ejemplo.invalid",
                cedula=n,
                agencia_id=1,
                rol="ADMIN",
            )
    _con_uno(entorno)

    assert _agregar(cliente, SEGUNDO).status_code == 200


def _sin_rol(cliente: TestClient, entorno: Entorno, monkeypatch: pytest.MonkeyPatch):
    """El segundo ingresó, se le quitó el rol y cambió de correo."""
    _con_uno(entorno)
    assert _agregar(cliente, SEGUNDO).status_code == 200
    fila = entorno.base.usuarios[2][1]
    cambiado = SEGUNDO | {"email": "nuevo.correo@ejemplo.invalid"}
    fila.update(
        KeyUsuario="user_b",
        Estado="Activo",
        RolesWorkOS="CAJERO",
        Email=cambiado["email"],
    )
    workos = entorno.workos
    workos.miembros.add("user_b")
    roles = {"user_a": "org-admin", "user_b": "org-cajero"}
    cambios: list[dict[str, object]] = []

    def membresias(*, user_id: str | None = None, **_: object):
        return [
            SimpleNamespace(
                id=f"om_{u}",
                user_id=u,
                status="active",
                roles=[{"slug": slug} for slug in rol.split(",")],
                role=None,
            )
            for u, rol in roles.items()
            if user_id in (None, u)
        ]

    def actualizar(*, organization_membership_id: str, **datos: object) -> None:
        cambios.append(datos)
        roles["user_b"] = ",".join(
            datos.get("role_slugs") or [datos["role_slug"]]  # type: ignore[arg-type,list-item]
        )

    monkeypatch.setattr(workos, "list_organization_memberships", membresias)
    monkeypatch.setattr(workos, "update_organization_membership", actualizar)
    monkeypatch.setattr(auth_service, "_revocar_sesiones", lambda _key: None)
    monkeypatch.setattr(
        auth_repository,
        "actualizar_rol",
        lambda _conn, _id, rol: fila.update(RolesWorkOS=rol),
    )
    monkeypatch.setattr(agencias_repository, "asignaciones", lambda _conn, _id: ["001"])
    return cambiado, fila, roles, cambios


def test_promueve_a_un_usuario_activo_conservando_sus_roles(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quitar el rol, cambiar el correo y devolverlo cuando queda un administrador."""
    cambiado, fila, _roles, cambios = _sin_rol(cliente, entorno, monkeypatch)

    parcial = _agregar(cliente, cambiado | {"cedula": TERCERA["cedula"]})
    assert parcial.json()["code"] == "USUARIO_DUPLICADO"

    r = _agregar(cliente, cambiado)

    assert r.status_code == 200, r.text
    assert r.json()["vigentes"] == 2
    assert sorted(fila["RolesWorkOS"].split(",")) == ["ADMIN", "CAJERO"]  # type: ignore[union-attr]
    assert sorted(cambios[0]["role_slugs"]) == ["org-admin", "org-cajero"]  # type: ignore[arg-type]
    assert _agregar(cliente, TERCERA).json()["vigentes"] == 3


def test_una_promocion_a_medias_no_deja_el_rol_en_el_proveedor(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cambiado, fila, roles, _cambios = _sin_rol(cliente, entorno, monkeypatch)

    @contextmanager
    def tx():
        antes = dict(fila)
        try:
            yield MagicMock()
        except BaseException:
            fila.update(antes)  # como el rollback
            raise

    def falla(_key: str) -> None:
        raise SQLAlchemyError("sin conexion")

    monkeypatch.setattr(service, "_transaccion_entidad_seguridad", tx)
    monkeypatch.setattr(auth_service, "_revocar_sesiones", falla)

    r = _agregar(cliente, cambiado)

    assert r.status_code == 503, r.text
    assert roles["user_b"] == "org-cajero"
    assert fila["RolesWorkOS"] == "CAJERO"

    monkeypatch.setattr(auth_service, "_revocar_sesiones", lambda _key: None)
    assert _agregar(cliente, cambiado).status_code == 200


def test_la_entidad_principal_tambien_completa_hasta_dos(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Sin organización en el registro vale WORKOS_ORGANIZATION_ID
    monkeypatch.setattr(
        workos_client,
        "get_settings",
        lambda: SimpleNamespace(workos_organization_id="org_principal"),
    )
    entorno.base.entidades[1]["IdOrganizacionWorkOS"] = None
    entorno.base.matrices[1] = "001"
    with entidad_actual.en_entidad(entidad_actual.Entidad(1)):
        entorno.base.insertar_usuario(
            None,
            username=PRIMER_ADMIN["username"],
            nombres="Ana",
            apellidos="Prueba",
            email=PRIMER_ADMIN["email"],
            cedula=PRIMER_ADMIN["cedula"],
            agencia_id=1,
            rol="ADMIN",
        )

    r = _agregar(cliente, SEGUNDO, entidad=1)

    assert r.status_code == 200, r.text
    assert r.json()["vigentes"] == 2
    assert _agregar(cliente, TERCERA, entidad=1).json()["vigentes"] == 3


def test_dos_peticiones_a_la_vez_no_duplican_al_mismo(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _con_uno(entorno)
    cerrojo, propio = threading.Lock(), threading.local()

    @contextmanager
    def tx():
        try:
            yield MagicMock()
        finally:
            # Como sp_getapplock de la transacción: se suelta al cerrarla
            if getattr(propio, "tomado", False):
                propio.tomado = False
                cerrojo.release()

    def bloquear(_conn: object) -> bool:
        cerrojo.acquire(timeout=10)
        propio.tomado = True
        return True

    lenta = entorno.base.insertar_usuario

    def insertar(conn: object, **datos: object) -> int:
        time.sleep(0.3)  # la otra petición llega mientras tanto
        return lenta(conn, **datos)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "_transaccion_entidad_seguridad", tx)
    monkeypatch.setattr(auth_repository, "bloquear_cambios_administrativos", bloquear)
    monkeypatch.setattr(auth_repository, "insertar_usuario", insertar)

    with ThreadPoolExecutor(2) as hilos:
        respuestas = list(hilos.map(lambda p: _agregar(cliente, p), (SEGUNDO, SEGUNDO)))

    assert [r.status_code for r in respuestas] == [200, 200]
    assert len(entorno.base.usuarios[2]) == 2
    assert len(entorno.constancias) == 1


def _reenviar(cliente: TestClient, id_usuario: object, entidad: int = 2):
    return cliente.post(f"{URL}/{entidad}/administradores/{id_usuario}/invitacion")


def test_una_invitacion_fallida_se_reenvia_desde_la_plataforma(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    _con_uno(entorno)
    entorno.workos.fallar_al_invitar = True
    assert _agregar(cliente, SEGUNDO).status_code == 503

    estado = cliente.get(f"{URL}/2/administradores").json()
    (pendiente,) = estado["sinIngresar"]
    assert estado["vigentes"] == 2
    assert pendiente["username"] == SEGUNDO["username"]
    assert pendiente["invitacionVigente"] is False

    entorno.workos.fallar_al_invitar = False
    r = _reenviar(cliente, pendiente["idUsuario"])

    assert r.status_code == 200, r.text
    assert [i.email for i in entorno.workos.pendientes()] == [SEGUNDO["email"]]
    (despues,) = cliente.get(f"{URL}/2/administradores").json()["sinIngresar"]
    assert despues["invitacionVigente"] is True
    # Quien ya ingresó, o no existe, no se invita
    ingresado = entorno.base.usuarios[2][0]["UsuarioID"]
    for otro in (ingresado, 999):
        assert _reenviar(cliente, otro).json()["code"] == "INVITACION_NO_APLICA"


def test_cada_concesion_queda_en_la_entidad_que_la_recibe(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    _con_uno(entorno)

    assert _agregar(cliente, SEGUNDO).status_code == 200

    ((entidad, constancia),) = entorno.constancias
    assert entidad == 2
    assert constancia.usuario is None
    assert constancia.cambios is not None
    assert constancia.cambios["despues"]["rol"] == "ADMIN"


def test_sin_registro_de_auditoria_no_hay_concesion(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cambiado, fila, roles, _cambios = _sin_rol(cliente, entorno, monkeypatch)

    @contextmanager
    def tx():
        antes = dict(fila)
        try:
            yield MagicMock()
        except BaseException:
            fila.update(antes)  # como el rollback
            raise

    def falla(_conn: object, _evento: EventoAuditoria) -> None:
        raise SQLAlchemyError("sin auditoria")

    monkeypatch.setattr(service, "_transaccion_entidad_seguridad", tx)
    monkeypatch.setattr(service, "registrar_en_transaccion", falla)

    r = _agregar(cliente, cambiado)

    assert r.status_code == 503, r.text
    assert roles["user_b"] == "org-cajero"
    assert fila["RolesWorkOS"] == "CAJERO"


@pytest.mark.parametrize("estado", ["Pendiente", "Aprobada"])
def test_la_concesion_reemplaza_la_solicitud_de_rol_pendiente(
    cliente: TestClient,
    entorno: Entorno,
    concedido: None,
    monkeypatch: pytest.MonkeyPatch,
    estado: str,
) -> None:
    cambiado, fila, roles, _cambios = _sin_rol(cliente, entorno, monkeypatch)
    entorno.abiertas[("UsuarioRoles", str(fila["UsuarioID"]))] = [(31, estado)]

    r = _agregar(cliente, cambiado)

    if estado == "Pendiente":
        assert r.status_code == 200, r.text
        assert entorno.canceladas == [(31, "org_coop_2")]
        assert "org-admin" in roles["user_b"]
    else:
        assert r.json()["code"] == "SOLICITUD_DE_ROLES_EN_CURSO"
        assert entorno.canceladas == []
        assert roles["user_b"] == "org-cajero"


def test_la_concesion_reemplaza_el_alta_pendiente_del_mismo_correo(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    _con_uno(entorno)
    alta = UsuarioCreate(
        username=SEGUNDO["username"],
        nombres=SEGUNDO["nombres"],
        apellidos=SEGUNDO["apellidos"],
        email=SEGUNDO["email"],
        cedula=SEGUNDO["cedula"],
        id_agencia="001",
        rol="ADMIN",
    )
    objetivo = aprobacion_alta.objetivo(alta)
    entorno.abiertas[(aprobacion_alta.TIPO, objetivo.id)] = [(32, "Pendiente")]

    assert _agregar(cliente, SEGUNDO).status_code == 200
    assert entorno.canceladas == [(32, "org_coop_2")]
