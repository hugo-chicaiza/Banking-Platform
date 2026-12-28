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
from app.modules.auth import agencias_repository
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
        self, *, user_id: str, **_filtros: object
    ) -> list[SimpleNamespace]:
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


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch) -> Entorno:
    base = BasePlataforma()
    workos = WorkOSInvitaciones()
    siembras: list[tuple[int, int | None]] = []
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

    return Entorno(base=base, workos=workos, siembras=siembras, eventos=eventos)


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

    uid = base.usuarios[2][0]["UsuarioID"]
    assert entorno.siembras == [(2, None), (2, uid)]
    assert len(base.usuarios[2]) == 1
    assert 1 not in base.usuarios
    # El solicitante es de otra entidad: el autor es el propio administrador nuevo
    assert base.asignaciones == [(2, uid, "001", uid, None)]

    assert len(workos.invitaciones) == 1
    inv = workos.invitaciones[0]
    assert inv.organization_id == "org_coop_2"
    assert inv.email == "admin.coop@ejemplo.invalid"
    assert inv.role_slug == "org-admin"
    assert inv.inviter_user_id is None

    assert [(e.accion, e.resultado) for e in eventos] == [
        ("PLATAFORMA_PRIMER_ADMIN_CREADO", "Exitoso"),
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Exitoso"),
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
    assert len(workos.pendientes()) == 1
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
    bueno = service.sembrar_entidad

    def sembrar_fallando(_id: int, *, id_usuario: int | None = None) -> None:
        raise SQLAlchemyError("sin conexion")

    monkeypatch.setattr(service, "sembrar_entidad", sembrar_fallando)
    fallo = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert fallo.status_code == 503
    assert fallo.json()["code"] == "SIEMBRA_NO_DISPONIBLE"
    assert [(e.accion, e.resultado) for e in entorno.eventos] == [
        ("PLATAFORMA_ENTIDAD_SEMBRADA", "Fallido")
    ]
    assert entorno.base.usuarios == {}

    monkeypatch.setattr(service, "sembrar_entidad", bueno)
    exito = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert exito.status_code == 200


def test_reintento_tras_fallo_de_la_invitacion(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.fallar_al_invitar = True
    fallo = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert fallo.status_code == 503
    assert len(entorno.base.usuarios[2]) == 1

    entorno.workos.fallar_al_invitar = False
    exito = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
    assert exito.status_code == 200, exito.text
    assert len(entorno.base.usuarios[2]) == 1
    assert len(entorno.workos.invitaciones) == 1
    creados = [
        e for e in entorno.eventos if e.accion == "PLATAFORMA_PRIMER_ADMIN_CREADO"
    ]
    assert [e.resultado for e in creados] == ["Exitoso", "Fallido"]


def test_quien_ya_esta_en_workos_sin_ser_miembro_tambien_se_invita(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_de_otra"
    for _ in range(2):
        respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
        assert respuesta.status_code == 200, respuesta.text
    assert len(entorno.workos.pendientes()) == 1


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
    assert len(workos.pendientes()) == 1


def test_quien_ya_es_miembro_se_vincula_sin_invitar(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_miembro"
    entorno.workos.miembros.add("user_miembro")

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["administrador"]["vinculado"] is True
    assert entorno.base.usuarios[2][0]["KeyUsuario"] == "user_miembro"
    assert entorno.workos.invitaciones == []


def test_entidad_activa_se_rechaza_sin_sembrar_ni_crear(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    entorno.base.entidades[2]["Estado"] = "A"
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)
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
    assert cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN).status_code == 200

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=OTRO)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["administrador"]["email"] == OTRO["email"]
    assert len(entorno.base.usuarios[2]) == 1
    assert [i.email for i in entorno.workos.pendientes()] == [OTRO["email"]]
    corregido = [
        e for e in entorno.eventos if e.accion == "PLATAFORMA_PRIMER_ADMIN_CREADO"
    ][-1]
    assert corregido.cambios is not None
    assert corregido.cambios["despues"]["camposCorregidos"] == ["username", "email"]


def test_no_se_corrige_el_correo_de_una_invitacion_ya_aceptada(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN).status_code == 200
    entorno.workos.conocidos[PRIMER_ADMIN["email"]] = "user_aceptado"
    entorno.workos.miembros.add("user_aceptado")

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=OTRO)

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "PRIMER_ADMIN_YA_ACEPTO"
    assert entorno.base.usuarios[2][0]["Email"] == PRIMER_ADMIN["email"]


def test_rechaza_segundo_admin_distinto_de_quien_ya_ingreso(
    cliente: TestClient, entorno: Entorno, concedido: None
) -> None:
    assert cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN).status_code == 200
    entorno.base.usuarios[2][0]["KeyUsuario"] = "user_admin"
    respuesta = cliente.post(f"{URL}/2/inicializacion", json=OTRO)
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

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)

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

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)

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

    respuesta = cliente.post(f"{URL}/2/inicializacion", json=PRIMER_ADMIN)

    assert respuesta.status_code == 200, respuesta.text
    assert vieja.state == "revoked"
    assert [i.role_slug for i in entorno.workos.pendientes()] == ["org-admin"]
