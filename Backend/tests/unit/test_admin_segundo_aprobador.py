"""Otorgar Administrador exige un segundo administrador, con o sin política institucional."""

# ruff: noqa: F811 - las fixtures importadas se reciben como parámetros

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones import servicio
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import aprobacion_alta, aprobacion_roles, service
from app.modules.auth.schemas import UsuarioCreate
from tests.unit.test_usuarios import (  # noqa: F401 - fixtures del mismo falso
    BASE,
    NUEVO,
    base,
    client,
    conn,
    workos,
)

ROLES = (aprobacion_roles.CODIGO_ADMINISTRADOR, aprobacion_roles.TIPO)
ALTA = (aprobacion_alta.CODIGO_ADMINISTRADOR, aprobacion_alta.TIPO)


def _actor(id_interno, *roles):
    return Actor("user_1", "org_1", "QA", id_interno, roles, frozenset(), ())


@pytest.fixture
def cola(monkeypatch):
    from app.modules.aprobaciones import router as aprobaciones

    llamadas = []
    estado = {"actor": _actor(1, "ADMIN")}
    monkeypatch.setattr(aprobaciones, "actual", lambda _: estado["actor"])
    monkeypatch.setattr(
        aprobaciones,
        "servicio",
        lambda: SimpleNamespace(solicitar=lambda *a: llamadas.append(a) or 123),
    )
    return SimpleNamespace(llamadas=llamadas, estado=estado)


@pytest.mark.parametrize(
    "cuerpo", [{"rol": "ADMIN"}, {"roles": ["CAJERO", "ADMIN"]}, {"roles": ["ADMIN"]}]
)
def test_agregar_administrador_solo_crea_solicitud(client, base, workos, cola, cuerpo):
    roles_proveedor = service._slugs(workos.membresias["user_2"])
    r = client.put(f"{BASE}/2/roles", json=cuerpo)

    assert r.status_code == 202, r.text
    assert r.json()["idSolicitud"] == 123
    assert cola.llamadas[0][1] == "SEG-ADMIN-ROL"
    # Ni la base ni el proveedor cambian antes de aprobar
    assert base.usuarios[2]["RolesWorkOS"] == "CAJERO"
    assert service._slugs(workos.membresias["user_2"]) == roles_proveedor


def test_crear_administrador_solo_crea_solicitud(client, base, workos, cola):
    cantidad, invitaciones = len(base.usuarios), list(workos.invitaciones)
    r = client.post(BASE, json={**NUEVO, "rol": "ADMIN"})

    assert r.status_code == 202, r.text
    assert cola.llamadas[0][1] == "SEG-ADMIN-ALTA"
    assert len(base.usuarios) == cantidad
    assert workos.invitaciones == invitaciones


def test_el_administrador_que_tambien_opera_en_caja_puede_solicitar(client, cola):
    cola.estado["actor"] = _actor(1, "ADMIN", "CAJERO")

    assert client.put(f"{BASE}/2/roles", json={"rol": "ADMIN"}).status_code == 202
    assert client.post(BASE, json={**NUEVO, "rol": "ADMIN"}).status_code == 202


def test_quien_no_es_administrador_no_solicita(client, cola):
    cola.estado["actor"] = _actor(1, "SUPERVISOR")

    assert client.put(f"{BASE}/2/roles", json={"rol": "ADMIN"}).status_code == 403
    assert client.post(BASE, json={**NUEVO, "rol": "ADMIN"}).status_code == 403
    assert cola.llamadas == []


@pytest.mark.parametrize("previos", ["CAJERO,ADMIN", "CAJERO"])
def test_quitar_administrador_y_otros_roles_se_aprueban_por_el_directorio(
    client, base, cola, previos
):
    base.usuarios[2]["RolesWorkOS"] = previos
    r = client.put(f"{BASE}/2/roles", json={"roles": ["CONTADOR"]})

    assert r.status_code == 202, r.text
    assert [llamada[1] for llamada in cola.llamadas] == ["SEG-DIRECTORIO"]
    assert base.usuarios[2]["RolesWorkOS"] == previos


def test_quien_opera_en_caja_no_propone_roles_ordinarios(client, cola):
    from app.modules.auth.directorio import OPERACION_DIRECTORIO, PERMISO

    mixto = Actor(
        "user_1", "org_1", "QA", 1, ("ADMIN", "CAJERO"), frozenset({PERMISO}), ()
    )
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        servicio.Servicio.puede_solicitar(
            mixto, OPERACION_DIRECTORIO, Objetivo("Directorio", "2", None)
        )


def test_copia_local_administrador_no_lo_restaura_en_el_proveedor(
    client, base, workos, cola
):
    base.usuarios[2]["RolesWorkOS"] = "CAJERO,ADMIN"
    antes = service._slugs(workos.membresias["user_2"])
    r = client.put(f"{BASE}/2/roles", json={"roles": ["ADMIN", "ASESOR"]})

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "ROLES_DESINCRONIZADOS"
    assert service._slugs(workos.membresias["user_2"]) == antes


def test_invitacion_de_administrador_no_se_redirige_a_otro_correo(client, base, workos):
    base.usuarios[3]["RolesWorkOS"] = "ADMIN"
    r = client.patch(f"{BASE}/3", json={"email": "otra.persona@correo.ec"})

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "CORREO_DE_ADMINISTRADOR"
    assert not [n for n, _ in workos.llamadas if n == "send_invitation"]


@pytest.mark.parametrize("llave", [ROLES, ALTA])
def test_aprueba_cualquier_otro_administrador_y_nadie_mas(llave):
    operacion = registro_inicial().obtener(*llave)

    assert operacion.permite_aprobar(_actor(9, "ADMIN"))
    assert operacion.permite_aprobar(_actor(9, "ADMIN", "CAJERO"))
    assert not operacion.permite_aprobar(_actor(9, "SUPERVISOR"))
    # Ni con un permiso suelto, ni por encargo de un administrador
    con_permiso = Actor(
        "s", "org_1", None, 9, ("SUPERVISOR",), frozenset({"seg:admin:aprobar"}), ()
    )
    assert not operacion.permite_aprobar(con_permiso)
    assert not servicio.delegable(operacion)
    assert not operacion.solicitud_directa


def test_la_persona_afectada_no_aprueba():
    operacion = registro_inicial().obtener(*ROLES)
    assert operacion.validar_aprobador is not None
    with pytest.raises(HTTPException, match="AUTOGESTION_NO_PERMITIDA"):
        operacion.validar_aprobador(Objetivo(aprobacion_roles.TIPO, "7", None), 7)
    operacion.validar_aprobador(Objetivo(aprobacion_roles.TIPO, "7", None), 8)


def test_la_solicitud_no_admite_otra_cosa_que_administrador(monkeypatch):
    fila = {"RolesWorkOS": "CAJERO", "KeyUsuario": "k", "Estado": "Activo"}
    manejador = aprobacion_roles.CambioRoles(administrador=True)
    monkeypatch.setattr(service, "get_organizacion_id", lambda: "org_1")
    monkeypatch.setattr(manejador, "_fila", lambda *_: fila)
    with pytest.raises(HTTPException, match="ROLES_DESINCRONIZADOS"):
        manejador.preparar(
            MagicMock(),
            Objetivo("UsuarioRoles", "2", None),
            {"rol": "CONTADOR"},
            date.today(),
        )
    with pytest.raises(HTTPException, match="DATOS_INVALIDOS"):
        aprobacion_alta.AltaUsuario(administrador=True).preparar(
            MagicMock(),
            aprobacion_alta.objetivo(UsuarioCreate.model_validate(NUEVO)),
            NUEVO,
            date.today(),
        )
