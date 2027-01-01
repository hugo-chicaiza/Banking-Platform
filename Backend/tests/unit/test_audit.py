"""Auditoría (F-04) y su uso en las operaciones de tarjetas."""

import logging
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import cooperativa
from app.core.security import audit
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.tarjetas import aprobacion, repository, router, service, sobre_pin
from tests.pin_version import DriverLimitesSQL
from tests.sesion import ID_AUDITORIA, simular_sesion
from tests.tarjetas_hsm import instalar
from tests.unit.test_tarjetas import BASE, FILA, PAYLOAD

EVENTO = audit.EventoAuditoria(
    accion="UPDATE",
    tabla="Tarjeta.Tarjeta",
    id_registro="1",
    resultado="Exitoso",
    usuario=None,
    ip="8.8.8.8",
    descripcion="x" * 600,
)


class _Conn:
    def __init__(self) -> None:
        self.parametros: dict | None = None
        self.connection = SimpleNamespace(driver_connection=DriverLimitesSQL())
        self.invalidated = False

    def invalidate(self) -> None:
        self.invalidated = True

    def execute(self, _sql, parametros):
        self.parametros = parametros

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None


def _cliente(monkeypatch, conn: _Conn | None = None) -> TestClient:
    monkeypatch.setattr(service.eventos, "pin_cambiado", lambda *_a: None)
    conn = conn if conn is not None else _Conn()
    app.dependency_overrides[cooperativa] = lambda: conn
    app.dependency_overrides[router.seguridad] = lambda: conn
    app.dependency_overrides[aprobaciones.actual] = lambda: Actor(
        "user_prueba",
        "org_auditoria_qa",
        "QA",
        ID_AUDITORIA,
        ("ASESOR",),
        frozenset(),
        ("001",),
    )
    app.dependency_overrides[aprobaciones.servicio] = lambda: None
    simular_sesion(app)
    monkeypatch.setattr(aprobacion, "id_solicitud", lambda *_: None)
    monkeypatch.setattr(repository, "insertar_historial", lambda *a: None)
    monkeypatch.setattr(repository, "obtener_envio", lambda *_a: None)
    servicio_sobre = SimpleNamespace(preparar=lambda *_a: "sobre-prueba")
    monkeypatch.setattr(sobre_pin, "obtener_servicio", lambda: servicio_sobre)
    # HSM simulado y SeguridadDB en memoria, con el PAN de la tarjeta 301 custodiado
    instalar(monkeypatch).custodiar()
    return TestClient(app)


def test_insertar_recorta_la_descripcion_a_la_columna():
    conn = _Conn()

    audit._insertar(conn, EVENTO)  # type: ignore[arg-type]

    assert conn.parametros is not None
    assert len(conn.parametros["descripcion"]) == 500
    assert conn.parametros["resultado"] == "Exitoso"


def test_insertar_guarda_los_roles_de_workos():
    from dataclasses import replace

    conn = _Conn()

    audit._insertar(conn, replace(EVENTO, roles="ADMIN"))  # type: ignore[arg-type]

    assert conn.parametros is not None
    assert conn.parametros["roles"] == "ADMIN"


def test_fallo_de_auditoria_no_rompe_ni_filtra_parametros(monkeypatch, caplog):
    def falla(_evento):
        raise SQLAlchemyError("INSERT parametros SECRETO")

    monkeypatch.setattr(audit, "_persistir", falla)
    caplog.set_level(logging.ERROR)

    audit.registrar(EVENTO)

    assert "SQLAlchemyError" in caplog.text
    assert "SECRETO" not in caplog.text


def test_escritura_exitosa_se_audita(monkeypatch, eventos_auditados):
    conn = _Conn()
    c = _cliente(monkeypatch, conn)
    activa = {**FILA, "estado_actual": "Activa", "pin_asignado": True}
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda _c, _i, **_k: activa)
    monkeypatch.setattr(repository, "marcar_pin_asignado", lambda _c, _i: None)
    try:
        r = c.post(f"{BASE}/301/pin")
    finally:
        app.dependency_overrides.clear()

    assert r.status_code == 204
    evento = eventos_auditados[0]
    assert (evento.accion, evento.id_registro, evento.resultado) == (
        "UPDATE",
        "301",
        "Exitoso",
    )
    # ip_cliente: "testclient" no es una IP válida y no va a la auditoría (ASVS 4.1.3)
    assert evento.usuario == ID_AUDITORIA and evento.ip == "desconocida"
    assert evento.descripcion == "TAR_PIN_REGENERADO"
    assert conn.connection.driver_connection.timeout == 0
    assert conn.connection.driver_connection.lock_timeout == -1
    assert conn.invalidated is False


def test_intento_fallido_se_audita_con_su_codigo(monkeypatch, eventos_auditados):
    conn = _Conn()
    c = _cliente(monkeypatch, conn)
    # FILA está Solicitada: todavía no admite PIN
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda _c, _i, **_k: FILA)
    try:
        r = c.post(f"{BASE}/301/pin")
    finally:
        app.dependency_overrides.clear()

    assert r.status_code == 409
    evento = eventos_auditados[0]
    assert evento.resultado == "Fallido"
    assert evento.descripcion.endswith("PIN_NO_PERMITIDO")
    assert conn.connection.driver_connection.timeout == 0
    assert conn.connection.driver_connection.lock_timeout == -1
    assert conn.invalidated is False


def test_emision_rechazada_se_audita_sin_id(monkeypatch, eventos_auditados):
    c = _cliente(monkeypatch)
    monkeypatch.setattr(repository, "obtener_cuenta", lambda _c, _i: None)
    try:
        c.post(BASE, json=PAYLOAD)
    finally:
        app.dependency_overrides.clear()

    evento = eventos_auditados[0]
    assert (evento.accion, evento.id_registro, evento.resultado) == (
        "INSERT",
        None,
        "Fallido",
    )
    assert evento.descripcion.endswith("CUENTA_NO_ENCONTRADA")


def test_lectura_de_tarjeta_audita_actor_y_recurso_sin_copiar_datos(
    monkeypatch, eventos_auditados
):
    c = _cliente(monkeypatch)
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda _c, _i, **_k: FILA)
    try:
        assert c.get(f"{BASE}/301").status_code == 200
    finally:
        app.dependency_overrides.clear()

    (evento,) = eventos_auditados
    assert evento.accion == "TAR_CONSULTADO"
    assert evento.tabla == "Tarjeta.Tarjeta"
    assert evento.id_registro == "301"
    assert evento.usuario == ID_AUDITORIA
    assert evento.resultado == "Exitoso"
    assert evento.descripcion == "GET /api/v1/tarjetas/{idTarjeta}"
    assert evento.cambios is None
    for campo in ("token_tarjeta", "numero_enmascarado", "nombre_tarjeta"):
        assert FILA[campo] not in repr(evento)
