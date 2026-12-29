from contextlib import contextmanager
from datetime import datetime
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security.auth import normalizar_roles
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.organizacion import repository, service
from app.modules.organizacion import router as organizacion_router
from app.modules.organizacion.router import router
from tests.sesion import simular_sesion, usuario_con_roles

RUTA = "/api/v1/agencias/001/estado"
RESTAURACION = "/api/v1/organizacion/agencias/001/restauracion"


@pytest.fixture
def ctx(monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    conn = MagicMock()
    conn.in_transaction.return_value = True
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("ADMIN"))
    leer = Mock(return_value={"id_agencia": "001", "estado": "A"})

    def guardar(_conn, id_agencia, _anterior, nuevo):
        leer.return_value = {"id_agencia": id_agencia, "estado": nuevo}
        return True

    escribir = Mock(side_effect=guardar)
    auditoria = Mock()
    monkeypatch.setattr(repository, "bloquear_agencia", leer)
    monkeypatch.setattr(
        repository, "bovedas_para_activar", Mock(return_value=(True, True))
    )
    monkeypatch.setattr(
        repository,
        "obtener_agencia",
        Mock(
            side_effect=lambda _conn, id_agencia, **_: {
                "IdAgencia": id_agencia,
                "Codigo": "SUC-001",
                "TipoAgencia": "Sucursal",
                "Estado": leer.return_value["estado"],
                "IdCiudad": 1,
                "Telefono": None,
                "Direccion": None,
                "FechaCreacion": datetime(2026, 1, 1),
                "ResolucionApertura": "CA-2026-01",
                "PermisoFuncionamiento": "SEPS-2026-01",
            }
        ),
    )
    monkeypatch.setattr(
        repository,
        "dependencias_activas",
        Mock(return_value=[]),
    )
    monkeypatch.setattr(repository, "bloquear_corte_asignaciones", Mock())
    monkeypatch.setattr(service, "_cajeros_vigentes", Mock(return_value=False))
    monkeypatch.setattr(repository, "actualizar_estado", escribir)
    monkeypatch.setattr(service, "encolar", auditoria)
    with TestClient(app) as cliente:
        yield app, cliente, conn, leer, escribir, auditoria


def test_admin_reactiva(ctx):
    anterior, nuevo = "I", "A"
    _, cliente, conn, leer, escribir, auditoria = ctx
    leer.return_value = {"id_agencia": "001", "estado": anterior}
    r = cliente.patch(RUTA, json={"estado": nuevo})
    assert r.status_code == 200, r.text
    assert r.json() == {"idAgencia": "001", "estado": nuevo}
    assert r.headers["cache-control"] == "no-store"
    leer.assert_called_once_with(conn, "001")
    escribir.assert_called_once_with(conn, "001", anterior, nuevo)
    auditoria.assert_called_once()
    conn.begin.return_value.__exit__.assert_called_once_with(None, None, None)


@pytest.mark.parametrize(
    "ruta",
    [
        RUTA,
        "/api/v1/organizacion/agencias/001/estado",
        "/api/v1/organizacion/agencias/001",
    ],
)
@pytest.mark.parametrize("mayor", [False, True])
def test_activacion_exige_mayor_y_pulmon_vinculadas(ctx, monkeypatch, ruta, mayor):
    _, cliente, conn, leer, escribir, auditoria = ctx
    leer.return_value["estado"] = "I"
    requisitos = Mock(return_value=(mayor, False))
    monkeypatch.setattr(repository, "bovedas_para_activar", requisitos)
    respuesta = cliente.patch(ruta, json={"estado": "A", "motivo": "Apertura"})
    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["code"] == "AGENCIA_SIN_BOVEDAS"
    assert len(respuesta.json()["bloqueos"]) == (1 if mayor else 2)
    requisitos.assert_called_once_with(conn, "001")
    escribir.assert_not_called()
    auditoria.assert_not_called()


@pytest.mark.parametrize("estado", ["A", "I", "C"])
def test_repetir_no_escribe_ni_repite_auditoria(ctx, estado):
    _, cliente, _, leer, escribir, auditoria = ctx
    leer.return_value = {"id_agencia": "001", "estado": estado}
    for _ in range(2):
        r = cliente.patch(RUTA, json={"estado": estado})
        assert r.status_code == 200 and r.json()["estado"] == estado
    escribir.assert_not_called()
    auditoria.assert_not_called()


@pytest.mark.parametrize(
    "anterior,nuevo", [("C", "A"), ("C", "I"), ("A", "C"), ("I", "C")]
)
def test_reapertura_y_cierre_no_habilitados(ctx, anterior, nuevo):
    _, cliente, conn, leer, escribir, _ = ctx
    leer.return_value = {"id_agencia": "001", "estado": anterior}
    r = cliente.patch(RUTA, json={"estado": nuevo})
    assert r.status_code == 409
    escribir.assert_not_called()
    assert conn.begin.return_value.__exit__.call_args.args[0] is HTTPException


def test_agencia_inexistente(ctx):
    _, cliente, _, leer, escribir, _ = ctx
    leer.return_value = None
    r = cliente.patch(RUTA, json={"estado": "I"})
    assert r.status_code == 404 and r.json()["code"] == "AGENCIA_NO_ENCONTRADA"
    escribir.assert_not_called()


@pytest.mark.parametrize(
    "roles",
    [
        ("CONTADOR",),
        ("SUPERVISOR",),
        ("CAJERO",),
        ("ASESOR",),
        ("AUDITOR",),
        (),
        normalizar_roles(["org-contador"], None),
    ],
)
def test_sin_rol_administrativo_no_toca_bd(ctx, roles):
    app, cliente, conn, leer, escribir, _ = ctx
    simular_sesion(app, usuario_con_roles(*roles))
    r = cliente.patch(RUTA, json={"estado": "I"})
    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"
    leer.assert_not_called()
    escribir.assert_not_called()
    conn.begin.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"estado": "Activo"},
        {"estado": "i"},
        {"estado": None},
        {"estado": 1},
        {"estado": "I", "nombre": "otro"},
        {"estado": "A", "idAgencia": "002"},
        {"estado": "E", "motivo": "Duplicada"},
        {"estado": "E", "motivo": "Duplicada", "confirmacion": "eliminar"},
        {"estado": "E", "motivo": "Duplicada", "confirmacion": "ELIMINAR "},
        {"estado": "E", "motivo": " ", "confirmacion": "ELIMINAR"},
        {"estado": "I", "confirmacion": "ELIMINAR"},
    ],
)
def test_body_solo_estado(ctx, payload):
    _, cliente, conn, leer, escribir, _ = ctx
    r = cliente.patch(RUTA, json=payload)
    assert r.status_code == 400
    leer.assert_not_called()
    escribir.assert_not_called()
    conn.begin.assert_not_called()


def test_actualizacion_no_confirmada_no_informa_exito(ctx):
    _, cliente, _, leer, escribir, auditoria = ctx
    leer.return_value["estado"] = "I"
    escribir.side_effect = None
    escribir.return_value = False
    r = cliente.patch(RUTA, json={"estado": "A"})
    assert r.status_code == 409
    auditoria.assert_not_called()


def test_eliminacion_solicita_aprobacion_sin_cambiar_estado(ctx, monkeypatch):
    _, cliente, _, leer, escribir, auditoria = ctx
    cola = Mock()
    cola.solicitar.return_value = 81
    monkeypatch.setattr(aprobaciones, "actual", lambda _: Mock(global_admin=True))
    monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    datos = {"estado": "E", "motivo": "Sucursal duplicada", "confirmacion": "ELIMINAR"}

    respuesta = cliente.patch(RUTA, json=datos)

    assert respuesta.status_code == 202
    assert respuesta.json()["idSolicitud"] == 81
    argumentos = cola.solicitar.call_args.args
    assert argumentos[1] == "ORG-AGENCIA-EDITAR"
    assert argumentos[2].id == "001"
    assert argumentos[3] == datos
    leer.assert_not_called()
    escribir.assert_not_called()
    auditoria.assert_not_called()


@pytest.mark.parametrize("estado", ["A", "I", "C"])
def test_eliminada_no_cambia_de_estado_por_la_ruta_operativa(ctx, estado):
    _, cliente, _, leer, escribir, auditoria = ctx
    leer.return_value["estado"] = "E"
    respuesta = cliente.patch(RUTA, json={"estado": estado})
    assert (respuesta.status_code, respuesta.json()["code"]) == (
        409,
        "AGENCIA_ELIMINADA",
    )
    escribir.assert_not_called()
    auditoria.assert_not_called()


def test_restauracion_deja_inactiva_y_registra_el_cambio(ctx, monkeypatch):
    _, cliente, conn, leer, escribir, auditoria = ctx
    leer.return_value["estado"] = "E"
    monkeypatch.setattr(
        aprobaciones, "actual", lambda _: Mock(global_admin=True, roles=("ADMIN",))
    )

    respuesta = cliente.post(RESTAURACION, json={"motivo": "Recuperar sucursal"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"idAgencia": "001", "estado": "I"}
    escribir.assert_called_once_with(conn, "001", "E", "I")
    cambios = auditoria.call_args.kwargs["cambios"]
    assert cambios["antes"]["estado"] == "E"
    assert cambios["despues"]["estado"] == "I"
    assert cambios["motivo"] == "Recuperar sucursal"


def test_restauracion_requiere_rol_administrativo_vigente(ctx, monkeypatch):
    _, cliente, conn, _, escribir, _ = ctx
    monkeypatch.setattr(aprobaciones, "actual", lambda _: Mock(roles=("SUPERVISOR",)))
    assert cliente.post(RESTAURACION, json={"motivo": "QA"}).status_code == 403
    conn.begin.assert_not_called()
    escribir.assert_not_called()


def test_auditor_no_puede_eliminar_ni_restaurar(ctx, monkeypatch):
    app, cliente, conn, _, escribir, _ = ctx
    identidad = Mock()
    monkeypatch.setattr(aprobaciones, "actual", identidad)
    simular_sesion(app, usuario_con_roles("AUDITOR"))

    assert (
        cliente.patch(
            RUTA, json={"estado": "E", "motivo": "QA", "confirmacion": "ELIMINAR"}
        ).status_code
        == 403
    )
    assert cliente.post(RESTAURACION, json={"motivo": "QA"}).status_code == 403
    identidad.assert_not_called()
    conn.begin.assert_not_called()
    escribir.assert_not_called()


@pytest.mark.parametrize("ruta", [RUTA, "/api/v1/organizacion/agencias/001/estado"])
def test_solicita_sin_desactivar(ctx, ruta, monkeypatch):
    cola = Mock()
    cola.solicitar.return_value = 81
    monkeypatch.setattr(aprobaciones, "actual", lambda _: Mock())
    monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    _, cliente, _, leer, escribir, auditoria = ctx
    r = cliente.patch(ruta, json={"estado": "I"})
    assert r.status_code == 202
    assert r.json()["idSolicitud"] == 81
    assert leer.return_value["estado"] == "A"
    escribir.assert_not_called()
    auditoria.assert_not_called()


@pytest.mark.parametrize("flujo", ["alta_asociada", "asignacion_existente"])
@pytest.mark.parametrize("estado", ["A", "I", "C"])
def test_guard_antes_de_workos_y_escritura_local(ctx, flujo, estado):
    _, _, conn, leer, _, _ = ctx
    orden = []
    leer.side_effect = lambda *a: (
        orden.append("agencia"),
        {"id_agencia": "001", "estado": estado},
    )[1]
    workos = Mock(side_effect=lambda: orden.append("workos"))
    guardar = Mock(side_effect=lambda: orden.append("guardar"))

    # Contrato de integración: AUT-06/AUT-11 todavía no tienen servicio real.
    # Ninguna invitación ni alta WorkOS se ejecuta en esta prueba.
    @contextmanager
    def flujo_futuro():
        with conn.begin():
            service.exigir_agencia_destino_activa(conn, "001")
            yield

    def ejecutar():
        with flujo_futuro():
            if flujo == "alta_asociada":
                workos()
            guardar()

    if estado == "A":
        ejecutar()
        assert orden == (
            ["agencia", "workos", "guardar"]
            if flujo == "alta_asociada"
            else ["agencia", "guardar"]
        )
        guardar.assert_called_once()
    else:
        with pytest.raises(HTTPException) as error:
            ejecutar()
        assert error.value.status_code == 409
        workos.assert_not_called()
        guardar.assert_not_called()
        assert orden == ["agencia"]


def test_guard_no_permite_validar_fuera_de_transaccion(ctx):
    _, _, conn, leer, _, _ = ctx
    conn.in_transaction.return_value = False
    with pytest.raises(RuntimeError, match="transacción"):
        service.exigir_agencia_destino_activa(conn, "001")
    leer.assert_not_called()


def test_slugs_no_amplian_permisos():
    # Los roles propios de WorkOS (admin, member) o sin prefijo no dan acceso
    assert normalizar_roles(["admin", "member", "contador"], None) == ()
    assert normalizar_roles(["org-contador"], None) == ("CONTADOR",)
    assert normalizar_roles(["org-aprobador-credito"], None) == ("APROBADOR_CREDITO",)
    # Lo guardado en RolesWorkOS es el nombre del sistema
    assert normalizar_roles(["ADMIN", "CONTADOR"], None) == ("ADMIN", "CONTADOR")
    assert normalizar_roles(None, "org-admin") == ("ADMIN",)


def test_no_desactivar_matriz(ctx, monkeypatch):
    _, cliente, _, _, escribir, auditoria = ctx

    monkeypatch.setattr(
        repository,
        "obtener_agencia",
        Mock(return_value={"TipoAgencia": "Matriz"}),
    )

    respuesta = cliente.patch(RUTA, json={"estado": "I"})

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "MATRIZ_NO_DESACTIVABLE"
    escribir.assert_not_called()
    auditoria.assert_not_called()


def test_no_desactivar_agencia_con_actividad(ctx, monkeypatch):
    _, cliente, _, _, escribir, auditoria = ctx

    monkeypatch.setattr(
        repository,
        "dependencias_activas",
        Mock(return_value=["Caja.JornadasCaja"]),
    )

    respuesta = cliente.patch(RUTA, json={"estado": "I"})

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "AGENCIA_CON_OPERACION"
    assert respuesta.json()["bloqueos"] == ["Caja.JornadasCaja"]
    escribir.assert_not_called()
    auditoria.assert_not_called()


def test_la_suspension_por_estado_lleva_el_aviso_a_la_segunda_persona(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, cliente, _, _, escribir, _ = ctx
    pedidas: list[dict] = []

    def solicitar(*args, **kwargs):
        pedidas.append(kwargs["cambios"])
        return lambda _: SolicitudAceptada(id_solicitud=7)

    monkeypatch.setattr(organizacion_router, "_solicitar_baja", solicitar)

    r = cliente.patch(
        RUTA,
        json={"estado": "I", "motivo": "Obras", "cierreDispuestoPorControl": True},
    )

    assert r.status_code == 202, r.text
    assert pedidas == [{"fechaAvisoCierre": None, "cierreDispuestoPorControl": True}]
    escribir.assert_not_called()
