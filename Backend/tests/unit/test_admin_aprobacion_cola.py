"""Administrador a través de la cola real: aplicación, solicitud desfasada y compensación."""

# ruff: noqa: F811 - las fixtures importadas se reciben como parámetros

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.modules.aprobaciones import identidad, lecturas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.servicio import Servicio
from app.modules.auth import aprobacion_alta, aprobacion_roles, directorio, service
from tests.unit.test_usuarios import (  # noqa: F401 - fixtures del mismo falso
    BASE,
    NUEVO,
    ORG,
    base,
    client,
    conn,
    workos,
)

CONTEXTO = ContextoAuditoria()
SOLICITANTE = Actor(
    "maker", ORG, "Ana", 1, ("ADMIN",), frozenset({directorio.PERMISO}), ()
)
APROBADOR = Actor("checker", ORG, "Beto", 9, ("ADMIN",), frozenset(), ())
SUPERVISOR = Actor("boss", ORG, "Sol", 8, ("SUPERVISOR",), frozenset(), ())


class _Seguridad:
    """Las tablas de la cola E0-08."""

    def __init__(self) -> None:
        self.solicitudes: dict[int, dict] = {}
        self.comprobantes: dict[int, bytes] = {}
        self.eventos: list[str] = []
        self.sin_catalogo = False
        self.fallar_al_auditar_ejecucion = False

    def scalar(self, sentencia, parametros=None):
        """Otra solicitud pendiente de la persona con otro tipo de objetivo."""
        assert "FROM Seguridad.SolicitudAprobacion" in str(sentencia)
        p = parametros or {}
        return (
            1
            if any(
                (s["TipoObjetivo"], s["IdObjetivo"], s["Estado"])
                == (p["tipo"], p["id"], "Pendiente")
                for s in self.solicitudes.values()
            )
            else None
        )

    def execute(self, sentencia, parametros=None):
        sql, p = str(sentencia), parametros or {}
        r = MagicMock()
        filas = r.mappings.return_value
        if "sp_getapplock" in sql:
            r.scalar_one.return_value = 0
        elif "Seguridad.TransaccionesInterfaz" in sql:
            operacion = next(
                o for o in registro_inicial().operaciones() if o.codigo == p["codigo"]
            )
            filas.first.return_value = (
                None
                if self.sin_catalogo
                else {
                    "BaseObjetivo": operacion.base,
                    "PermisoAprobacion": operacion.permiso_aprobacion,
                    "RolesEjecucion": '["ADMIN"]',
                }
            )
        elif "SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion" in sql:
            r.scalar.return_value = None
        elif "OUTPUT inserted.IdSolicitud" in sql:
            id_ = len(self.solicitudes) + 1
            self.solicitudes[id_] = {
                "IdSolicitud": id_,
                "IdOrganizacion": p["org"],
                "CodigoTransaccion": p["codigo"],
                "TipoObjetivo": p["tipo"],
                "IdObjetivo": p["objetivo"],
                "IdAgencia": p["agencia"],
                "Estado": "Pendiente",
                "SolicitadoPor": p["actor"],
                "NombreSolicitante": p["nombre"],
                "IdInternoSolicitante": p["interno"],
                "ResueltoPor": None,
                "NombreResolutor": None,
                "IdInternoResolutor": None,
                "FechaSolicitud": datetime(2026, 12, 29),
                "FechaResolucion": None,
                "Comentario": None,
                "CodigoError": None,
                "Intentos": 0,
                "VersionObjetivo": p["version"],
                "Contenido": p["contenido"],
                "HashContenido": p["hash"],
            }
            r.scalar_one.return_value = id_
        elif "UPDATE Seguridad.SolicitudAprobacion" in sql:
            fila = self.solicitudes[p["id"]]
            if "SET Estado='Aprobada'" in sql:
                fila.update(
                    Estado="Aprobada",
                    ResueltoPor=p["actor"],
                    NombreResolutor=p["nombre"],
                    IdInternoResolutor=p["interno"],
                )
            elif "SET Estado='Ejecutada'" in sql:
                fila["Estado"] = "Ejecutada"
            elif "SET Estado='Fallida'" in sql:
                fila.update(Estado="Fallida", CodigoError=p["error"])
            elif "Intentos=Intentos+1" in sql:
                fila["Intentos"] += 1
        elif "SELECT HashContenido" in sql:
            r.scalar.return_value = self.comprobantes.get(p["id"])
        elif "SELECT 1 FROM Seguridad.AprobacionAplicada" in sql:
            r.scalar.return_value = 1 if p["id"] in self.comprobantes else None
        elif "INSERT Seguridad.AprobacionAplicada" in sql:
            self.comprobantes[p["id"]] = p["hash"]
        elif "INSERT Auditoria.EventoPendiente" in sql:
            if self.fallar_al_auditar_ejecucion and self.comprobantes:
                raise SQLAlchemyError("sin red")
            self.eventos.append(p["codigo"])
        elif "FROM Seguridad.SolicitudAprobacionEvento" in sql:
            filas.all.return_value = []
        elif "FROM Seguridad.SolicitudAprobacion" in sql:
            filas.first.return_value = dict(self.solicitudes[p["id"]])
        return r


@pytest.fixture
def cola(monkeypatch, client):
    from app.modules.aprobaciones import router as aprobaciones

    tablas = _Seguridad()
    motor = MagicMock()
    motor.connect.return_value.__enter__.return_value = tablas
    motor.begin.return_value.__enter__.return_value = tablas
    actores = {a.sujeto: a for a in (SOLICITANTE, APROBADOR, SUPERVISOR)}
    cola = Servicio(motor, motor, registro_inicial(), lambda s, _: actores[s])
    monkeypatch.setattr(aprobaciones, "actual", lambda _: SOLICITANTE)
    monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    monkeypatch.setattr(identidad, "vigente", lambda s, _: actores[s])
    monkeypatch.setattr(aprobacion_roles, "get_engine", lambda _: motor)
    monkeypatch.setattr(aprobacion_alta, "get_engine", lambda _: motor)
    monkeypatch.setattr(aprobacion_roles, "get_workos", service.get_workos)
    monkeypatch.setattr(
        aprobacion_roles, "jornada_abierta_de_usuario", lambda *_, **__: None
    )
    monkeypatch.setattr(
        aprobacion_roles.segregacion, "validar_asignacion", lambda *_: None
    )
    monkeypatch.setattr(
        aprobacion_roles.agencias_repository, "asignaciones", lambda *_: ["001"]
    )
    monkeypatch.setattr(service, "_serializar_cambios_administrativos", lambda *_: None)
    monkeypatch.setattr(service, "bloquear_corte_caja", lambda *_: None)
    return SimpleNamespace(servicio=cola, tablas=tablas)


def _pedir_rol(client) -> None:
    r = client.put(f"{BASE}/2/roles", json={"roles": ["CAJERO", "ADMIN"]})
    assert r.status_code == 202, r.text


def _aprobar(cola, id_=1):
    return cola.servicio.aprobar(APROBADOR, id_, None, CONTEXTO)


def test_aprobar_otorga_el_rol(client, base, workos, cola):
    _pedir_rol(client)

    assert _aprobar(cola)["estado"] == "Ejecutada"
    assert "ADMIN" in base.usuarios[2]["RolesWorkOS"]
    assert "org-admin" in service._slugs(workos.membresias["user_2"])


def _foto_de(monkeypatch, base) -> None:
    """La fotografía del directorio sale de la misma fila falsa."""

    def foto(_self, _conn, objetivo):
        fila = base.usuarios[int(objetivo.id)]
        antes = {
            "estado": fila["Estado"],
            "roles": fila["RolesWorkOS"].split(","),
            "agencia": "001",
            "desde": None,
            "hasta": None,
            "soporte": False,
        }
        return antes, repr(antes)

    monkeypatch.setattr(directorio.Directorio, "_foto", foto)


def _movimiento(client, **datos):
    return client.post(f"{BASE}/directorio/movimientos", json=datos)


def test_una_sola_solicitud_de_roles_por_persona(
    client, base, workos, cola, monkeypatch
):
    _foto_de(monkeypatch, base)
    _pedir_rol(client)
    for r in (
        client.put(f"{BASE}/2/roles", json={"rol": "ASESOR"}),
        _movimiento(client, accion="Cambio", usuario=2, roles=["ASESOR"]),
    ):
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"
    assert len(cola.tablas.solicitudes) == 1

    cola.tablas.solicitudes.clear()
    r = client.put(f"{BASE}/2/roles", json={"rol": "ASESOR"})
    assert r.status_code == 202, r.text
    r = client.put(f"{BASE}/2/roles", json={"roles": ["CAJERO", "ADMIN"]})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"
    assert [s["CodigoTransaccion"] for s in cola.tablas.solicitudes.values()] == [
        "SEG-DIRECTORIO"
    ]
    assert base.usuarios[2]["RolesWorkOS"] == "CAJERO"


def test_el_directorio_no_duplica_la_aprobacion_de_administrador(
    client, base, cola, monkeypatch
):
    _foto_de(monkeypatch, base)
    r = _movimiento(client, accion="Cambio", usuario=2, roles=["CAJERO", "ADMIN"])

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "ADMIN_POR_SEPARADO"
    assert cola.tablas.solicitudes == {}


def test_la_baja_se_solicita_aunque_haya_roles_pendientes(
    client, base, cola, monkeypatch
):
    _foto_de(monkeypatch, base)
    _pedir_rol(client)
    service.politica_roles.institucional().politica = None

    r = _movimiento(client, accion="Baja", usuario=2)

    assert r.status_code == 202, r.text


def test_alta_del_mismo_correo_por_una_sola_via(client, cola):
    _pedir_alta(client)
    r = _movimiento(client, accion="Alta", alta={**NUEVO, "rol": "ADMIN"})

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "SOLICITUD_YA_PENDIENTE"


def test_sin_politica_no_se_crea_una_decision_inaplicable(
    client, base, cola, monkeypatch
):
    _foto_de(monkeypatch, base)
    service.politica_roles.institucional().politica = None

    r = client.put(f"{BASE}/2/roles", json={"rol": "ASESOR"})

    assert r.status_code == 503, r.text
    assert r.json()["code"] == "POLITICA_ROLES_NO_CONFIGURADA"
    assert cola.tablas.solicitudes == {}


def test_roles_cambiados_despues_cierran_la_solicitud_sin_bloquear(
    client, base, workos, cola
):
    _pedir_rol(client)
    base.usuarios[2]["RolesWorkOS"] = "ASESOR"
    workos.membresias["user_2"].role = {"slug": "org-asesor"}

    with pytest.raises(Exception, match="ROLES_DESINCRONIZADOS"):
        _aprobar(cola)

    assert cola.tablas.solicitudes[1]["Estado"] == "Fallida"
    assert base.usuarios[2]["RolesWorkOS"] == "ASESOR"


def test_cambio_de_correo_invalida_la_aprobacion(client, base, workos, cola):
    _pedir_rol(client)
    r = client.patch(f"{BASE}/2", json={"email": "nuevo@correo.ec"})
    assert r.status_code == 200, r.text

    with pytest.raises(Exception, match="SOLICITUD_DESACTUALIZADA"):
        _aprobar(cola)

    assert cola.tablas.solicitudes[1]["Estado"] == "Fallida"
    assert "org-admin" not in service._slugs(workos.membresias["user_2"])


def test_efecto_parcial_no_se_cierra(client, base, workos, cola):
    _pedir_rol(client)
    membresia = workos.membresias["user_2"]
    membresia.roles = [{"slug": "org-admin"}, {"slug": "org-asesor"}]

    with pytest.raises(Exception, match="PENDIENTE_RECUPERACION"):
        _aprobar(cola)

    assert cola.tablas.solicitudes[1]["Estado"] == "Aprobada"


def test_la_baja_no_espera_por_la_solicitud(client, base, monkeypatch, cola):
    monkeypatch.setattr(
        service.repository, "cambio_roles_en_recuperacion", lambda *_: True
    )
    r = client.patch(f"{BASE}/2", json={"nombres": "Rosa"})
    assert r.json()["code"] == "USUARIO_EN_CONCILIACION"

    r = client.patch(f"{BASE}/2", json={"estado": "Inactivo"})
    assert r.status_code == 200, r.text
    assert base.usuarios[2]["Estado"] == "Inactivo"


@pytest.mark.parametrize(
    ("roles", "permisos", "codigo"),
    [
        (("ADMIN",), {directorio.PERMISO}, 202),
        (("ADMIN", "AUDITOR"), {directorio.PERMISO}, 202),
        (("ADMIN",), set(), 403),
        (("ADMIN", "CAJERO"), {directorio.PERMISO}, 403),
    ],
)
@pytest.mark.parametrize("estado", ["Bloqueado", "Inactivo"])
def test_cortar_el_acceso_no_depende_de_la_cola_ni_de_sus_permisos(
    client, base, workos, cola, monkeypatch, roles, permisos, codigo, estado
):
    """Solo el cambio de roles exige el permiso; el corte urgente es inmediato."""
    from app.modules.aprobaciones import router as aprobaciones

    _foto_de(monkeypatch, base)
    actor = replace(SOLICITANTE, roles=roles, permisos=frozenset(permisos))
    monkeypatch.setattr(aprobaciones, "actual", lambda _: actor)

    r = client.put(f"{BASE}/2/roles", json={"rol": "ASESOR"})
    assert r.status_code == codigo, r.text
    pendientes = [s["Estado"] for s in cola.tablas.solicitudes.values()]
    assert pendientes == (["Pendiente"] if codigo == 202 else [])
    assert base.usuarios[2]["RolesWorkOS"] == "CAJERO"

    cuerpo = {"estado": estado}
    if estado == "Bloqueado":
        cuerpo["motivo"] = "Fraude"
    r = client.patch(f"{BASE}/2", json=cuerpo)
    assert r.status_code == 200, r.text
    assert base.usuarios[2]["Estado"] == estado
    assert workos.membresias["user_2"].status == "inactive"
    assert ("revoke_session", "session_a") in workos.llamadas


def test_retirar_roles_no_espera_por_una_solicitud_de_administrador(
    client, base, workos, monkeypatch, cola
):
    base.usuarios[2]["RolesWorkOS"] = "CAJERO,AUDITOR"
    membresia = workos.membresias["user_2"]
    membresia.roles = [{"slug": "org-cajero"}, {"slug": "org-auditor"}]
    membresia.role = None
    monkeypatch.setattr(
        service.repository,
        "cambio_roles_en_recuperacion",
        # Solo hay una de Administrador aprobada y sin terminar
        lambda _c, _u, _o, ignorar_administrador=False: not ignorar_administrador,
    )

    suma = client.put(f"{BASE}/2/roles", json={"roles": ["CAJERO", "ASESOR"]})
    assert suma.json()["code"] == "USUARIO_EN_CONCILIACION"

    _foto_de(monkeypatch, base)
    retiro = client.put(f"{BASE}/2/roles", json={"roles": ["CAJERO"]})
    assert retiro.status_code == 202, retiro.text


def test_correo_y_reactivacion_de_un_administrador(
    client, base, workos, cola, monkeypatch
):
    _pedir_rol(client)
    _aprobar(cola)

    r = client.patch(f"{BASE}/2", json={"email": "otro@correo.ec"})
    assert r.json()["code"] == "CORREO_DE_ADMINISTRADOR", r.text
    assert base.usuarios[2]["Email"] == "u2@correo.ec"

    base.usuarios[2]["Estado"] = "Inactivo"
    r = client.patch(f"{BASE}/2", json={"estado": "Activo"})
    assert r.json()["code"] == "REACTIVACION_DE_ADMINISTRADOR", r.text

    # El camino indicado funciona: quitar el rol, con aprobación, y reactivar
    _foto_de(monkeypatch, base)
    r = client.put(f"{BASE}/2/roles", json={"roles": ["CAJERO"]})
    assert r.status_code == 202, r.text
    base.usuarios[2]["RolesWorkOS"] = "CAJERO"
    workos.membresias["user_2"].role = {"slug": "org-cajero"}
    workos.membresias["user_2"].roles = None
    r = client.patch(f"{BASE}/2", json={"estado": "Activo"})
    assert r.status_code == 200, r.text


def test_usuario_sin_vinculo_no_admite_la_solicitud(client, cola):
    r = client.put(f"{BASE}/3/roles", json={"rol": "ADMIN"})

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "USUARIO_NO_HABILITADO"


@pytest.mark.parametrize("ruta", ["rol", "alta"])
def test_sin_la_migracion_responde_503_y_no_otorga(client, base, cola, ruta):
    cola.tablas.sin_catalogo = True
    cantidad = len(base.usuarios)
    r = (
        client.put(f"{BASE}/2/roles", json={"rol": "ADMIN"})
        if ruta == "rol"
        else client.post(BASE, json={**NUEVO, "rol": "ADMIN"})
    )

    assert r.status_code == 503, r.text
    assert r.json()["code"] == "OPERACION_NO_CONFIGURADA"
    assert base.usuarios[2]["RolesWorkOS"] == "CAJERO"
    assert len(base.usuarios) == cantidad


def _pedir_alta(client) -> None:
    r = client.post(BASE, json={**NUEVO, "rol": "ADMIN"})
    assert r.status_code == 202, r.text


def test_aprobar_el_alta_invita(client, base, workos, cola):
    cantidad = len(base.usuarios)
    _pedir_alta(client)

    assert _aprobar(cola)["estado"] == "Ejecutada"
    assert len(base.usuarios) == cantidad + 1
    assert [n for n, _ in workos.llamadas if n == "send_invitation"]


def test_la_invitacion_con_comprobante_se_conserva(client, workos, cola):
    _pedir_alta(client)
    cola.tablas.fallar_al_auditar_ejecucion = True

    with pytest.raises(Exception, match="PENDIENTE_RECUPERACION"):
        _aprobar(cola)

    assert not [n for n, _ in workos.llamadas if n == "revoke_invitation"]


def test_la_invitacion_sin_comprobante_se_revoca(client, workos, cola, monkeypatch):
    _pedir_alta(client)
    original = cola.tablas.execute

    def sin_comprobante(sentencia, parametros=None):
        if "INSERT Seguridad.AprobacionAplicada" in str(sentencia):
            raise SQLAlchemyError("sin red")
        return original(sentencia, parametros)

    monkeypatch.setattr(cola.tablas, "execute", sin_comprobante)

    with pytest.raises(Exception, match="PENDIENTE_RECUPERACION"):
        _aprobar(cola)

    assert [n for n, _ in workos.llamadas if n == "revoke_invitation"]


def test_solo_quien_puede_decidir_ve_a_la_persona(client, cola):
    _pedir_alta(client)

    persona = lecturas.detalle(cola.servicio, APROBADOR, 1).persona
    assert persona is not None
    assert persona.email == NUEVO["email"].lower()
    assert persona.identificacion.startswith("*")
    assert persona.identificacion.endswith(NUEVO["cedula"][-4:])
    assert lecturas.detalle(cola.servicio, SOLICITANTE, 1).persona is not None
    assert lecturas.detalle(cola.servicio, SUPERVISOR, 1).persona is None
