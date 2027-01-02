"""TAR-01..06 sin BD, con el repositorio simulado.

401 y 403 quedan para cuando exista F-03. Mientras tanto se prueba que las rutas se
cierran fuera de development.
"""

import json
import logging
import re
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.core.database.db import cooperativa
from app.core.security.auth import ROLES
from app.core.security.hsm import HsmNoDisponible, es_pin_debil
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.tarjetas import (
    aprobacion,
    ciclo,
    pruebas_router,
    repository,
    router,
    schemas,
    service,
)
from tests.pin_version import DriverLimitesSQL
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles
from tests.tarjetas_hsm import HSM, PAN, instalar, pin_generado, pin_valido

BASE = "/api/v1/tarjetas"
PAYLOAD = {
    "idCuenta": 4,
    "idProducto": 4,
    "idSubProducto": 3,
    "tipoTarjeta": "Debito",
    "nombreTarjeta": "MARIA MENDOZA",
}
CUENTA = {
    "id_cuenta": 4,
    "id_cliente": 4,
    "id_agencia": "002",
    "estado": "Activa",
    "nombres": "Maria",
    "apellidos": None,
}
FILA = {
    "id_tarjeta": 301,
    "token_tarjeta": "tok_x",
    "numero_enmascarado": "5000 00** **** 1234",
    "tipo_tarjeta": "Debito",
    "nombre_tarjeta": "MARIA MENDOZA",
    "id_cliente": 4,
    "id_cuenta": 4,
    "id_producto": 4,
    "estado_actual": "Solicitada",
    "creado_por": 2,
    "id_agencia": "001",
    "motivo_estado": "PEDIDO_CLIENTE",
    "es_extension": False,
    "id_tarjeta_titular": None,
    "pin_asignado": False,
    "fecha_solicitud": date(2026, 11, 1),
    "fecha_resolucion": None,
    "fecha_emision": date(2026, 11, 1),
    "fecha_expiracion": date(2031, 11, 1),
}
SUBPRODUCTO = {
    "id_sub_producto": 3,
    "estado": "A",
    "codigo_sub_producto": "TDB001-MC",
    "id_bin": 1,
    "codigo_bin": "500000",
    "estado_bin": "A",
}


class _Conn:
    def __init__(self) -> None:
        self.connection = SimpleNamespace(driver_connection=DriverLimitesSQL())
        self.invalidated = False
        self.commits = 0
        self.rollbacks = 0
        self.falla_commit: Exception | None = None

    def invalidate(self) -> None:
        self.invalidated = True

    def commit(self) -> None:
        if self.falla_commit is not None:
            raise self.falla_commit
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


@pytest.fixture()
def conns():
    return SimpleNamespace(coop=_Conn(), seg=_Conn(), inscripciones=[])


@pytest.fixture(autouse=True)
def fuera_de_produccion(monkeypatch):
    """El CI corre sin .env (APP_ENV=production por defecto): el PIN pad simulado se
    prueba como en development.
    """
    monkeypatch.setattr(
        pruebas_router, "get_settings", lambda: SimpleNamespace(app_env="development")
    )


@pytest.fixture(autouse=True)
def seg(monkeypatch):
    """HSM simulado con claves fijas y SeguridadDB (PAN ficticio, TarjetaPIN) en memoria."""
    return instalar(monkeypatch)


@pytest.fixture(autouse=True)
def dependencias_e610(monkeypatch):
    monkeypatch.setattr(
        service.requisitos_producto, "exigir", lambda *_a: None
    )  # Sus reglas se prueban en test_requisitos_producto.py
    monkeypatch.setattr(repository, "obtener_envio", lambda *_a: None)
    monkeypatch.setattr(repository, "agencia_solicitud", lambda *_a: None)
    monkeypatch.setattr(
        repository, "motivo_estado", lambda *_a: {"permite_desbloqueo": True}
    )
    monkeypatch.setattr(
        repository, "motivos_estado_vigentes", lambda *_a: ["PEDIDO_CLIENTE"]
    )
    monkeypatch.setattr(
        repository,
        "ultimo_bloqueo",
        lambda *_a: {"realizado_por": 2, "bloqueo_pin": False},
    )
    monkeypatch.setattr(repository, "marcar_sobre_descargado", lambda *_a: None)
    # El aviso del PIN se prueba en test_eventos_avisos.py
    avisos: list[int] = []
    monkeypatch.setattr(
        service.eventos, "pin_cambiado", lambda _c, tarjeta: avisos.append(tarjeta)
    )
    sobre = SimpleNamespace(
        preparar=lambda *_a: "sobre-prueba", descartar=lambda *_a: None
    )
    monkeypatch.setattr(service.sobre_pin, "obtener_servicio", lambda: sobre)
    return SimpleNamespace(avisos=avisos)


@pytest.fixture()
def client(conns, monkeypatch):
    app.dependency_overrides[cooperativa] = lambda: conns.coop
    app.dependency_overrides[router.seguridad] = lambda: conns.seg
    app.dependency_overrides[aprobaciones.actual] = lambda: Actor(
        "user_prueba", "org_prueba", "QA", 1, ("ASESOR",), frozenset(), ("002",)
    )
    app.dependency_overrides[aprobaciones.servicio] = lambda: None
    monkeypatch.setattr(
        aprobacion, "programar", lambda *args: conns.inscripciones.append(args)
    )
    monkeypatch.setattr(aprobacion, "publicar_al_solicitar", lambda *_: 37)
    monkeypatch.setattr(aprobacion, "id_solicitud", lambda *_: None)
    monkeypatch.setattr(aprobacion, "gestionada", lambda *_: False)
    simular_sesion(app, replace(USUARIO, id_agencia=CUENTA["id_agencia"]))
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.fixture()
def emision(monkeypatch):
    """Repositorio listo para emitir; guarda lo que se inserta."""
    capturado: dict[str, Any] = {}
    monkeypatch.setattr(repository, "obtener_cuenta", lambda c, i: CUENTA)
    monkeypatch.setattr(
        repository,
        "obtener_producto",
        lambda c, i: {"tipo_producto": "Tarjeta", "estado": "A"},
    )
    monkeypatch.setattr(
        repository, "obtener_subproducto_con_bin", lambda c, i, s: SUBPRODUCTO
    )
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda c, i, **k: FILA)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, i: True)
    monkeypatch.setattr(service, "cliente_elegible", lambda *_a: (True, []))
    monkeypatch.setattr(repository, "principal_viva", lambda *_a: False)

    def insertar(_conn, datos):
        capturado["tarjeta"] = datos
        return 301

    monkeypatch.setattr(repository, "insertar_tarjeta", insertar)
    monkeypatch.setattr(
        repository,
        "insertar_envio",
        lambda *a: capturado.__setitem__("envio", a),
    )
    monkeypatch.setattr(
        repository,
        "insertar_historial",
        lambda *a: capturado.__setitem__("historial", a),
    )
    return capturado


def _code(respuesta) -> str:
    return respuesta.json()["code"]


# TAR-01


def test_emitir_201_nace_solicitada_sin_pin_pan_ni_hash(client, conns, emision):
    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 201
    cuerpo = r.json()
    assert cuerpo["estadoActual"] == "Solicitada"
    assert cuerpo["pinAsignado"] is False
    assert cuerpo["idSolicitudAprobacion"] == 37
    [(conexion, id_tarjeta, actor, agencia)] = conns.inscripciones
    assert (conexion, id_tarjeta, actor.id_interno, agencia) == (
        conns.coop,
        301,
        1,
        "002",
    )
    assert cuerpo["fechaSolicitud"] == "2026-11-01"
    assert cuerpo["fechaResolucion"] is None
    assert "hashNumeroTarjeta" not in cuerpo
    assert conns.coop.commits == 1
    assert "envio" not in emision
    assert emision["historial"][2:5] == ("CambioEstado", None, "Solicitada")
    assert r.headers["cache-control"] == "no-store"


def test_emitir_exige_la_agencia_confirmada(client, conns, emision):
    simular_sesion(app, replace(USUARIO, id_agencia=None))
    app.dependency_overrides[aprobaciones.actual] = lambda: Actor(
        "user_prueba", "org_prueba", "QA", 1, ("ADMIN",), frozenset(), ("001", "002")
    )
    respuesta = client.post(BASE, json=PAYLOAD)

    assert (respuesta.status_code, _code(respuesta)) == (403, "AGENCIA_REQUERIDA")
    assert not conns.inscripciones and not emision and conns.coop.commits == 0


def test_emitir_desde_otra_agencia_conserva_agencia_de_la_cuenta(
    client, conns, emision
):
    simular_sesion(app, replace(USUARIO, id_agencia="001"))
    app.dependency_overrides[aprobaciones.actual] = lambda: Actor(
        "user_prueba", "org_prueba", "QA", 1, ("ASESOR",), frozenset(), ("001",)
    )
    respuesta = client.post(BASE, json=PAYLOAD)

    assert respuesta.status_code == 201, respuesta.text
    assert emision["tarjeta"]["id_agencia"] == "002"
    assert conns.inscripciones[0][-1] == "001"


@pytest.mark.parametrize(
    ("estado", "motivo", "evento"),
    [
        ("Bloqueada", "ROBO", "Reposicion"),
        ("Activa", None, "Renovacion"),
    ],
)
def test_reemision_vincula_nueva_y_solo_cancela_reposicion_al_solicitar(
    client, conns, emision, monkeypatch, estado, motivo, evento
):
    anterior = {
        **FILA,
        "id_tarjeta": 300,
        "estado_actual": estado,
        "motivo_estado": motivo,
        "fecha_expiracion": date(2026, 12, 1),
    }
    cancelar = []
    monkeypatch.setattr(
        repository,
        "obtener_tarjeta",
        lambda conn, id_, **_: (
            anterior if id_ == 300 else {**FILA, "id_tarjeta_reemplazada": 300}
        ),
    )
    monkeypatch.setattr(
        repository,
        "actualizar_estado",
        lambda _, id_, nuevo, **_kw: cancelar.append((id_, nuevo)),
    )
    monkeypatch.setattr(repository, "existe_transicion", lambda *_: True)
    monkeypatch.setattr(
        repository, "principal_viva", lambda _c, _cuenta, excluir: excluir != 300
    )
    monkeypatch.setattr(repository, "reemision_vigente", lambda *_: False)
    monkeypatch.setattr(ciclo, "hoy", lambda: date(2026, 11, 27))
    monkeypatch.setattr(ciclo, "dias", lambda *_: 30)

    respuesta = client.post(BASE, json={**PAYLOAD, "idTarjetaReemplazada": 300})

    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["idTarjetaReemplazada"] == 300
    assert emision["tarjeta"]["id_reemplazada"] == 300
    assert emision["historial"][2] == evento
    assert cancelar == ([(300, "Cancelada")] if evento == "Reposicion" else [])
    assert conns.inscripciones[0][1] == 301


@pytest.mark.parametrize(
    ("cuenta", "en_curso", "codigo"),
    [
        (99, False, "TARJETA_NO_ENCONTRADA"),
        (4, True, "TARJETA_REEMISION_VIGENTE"),
        (4, False, "TARJETA_NO_REEMITIBLE"),
    ],
)
def test_reemision_rechaza_cuenta_ajena_reintento_y_fuera_de_plazo(
    client, conns, emision, monkeypatch, cuenta, en_curso, codigo
):
    anterior = {
        **FILA,
        "id_tarjeta": 300,
        "id_cuenta": cuenta,
        "estado_actual": "Activa",
    }
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda *_a, **_kw: anterior)
    monkeypatch.setattr(repository, "reemision_vigente", lambda *_: en_curso)
    monkeypatch.setattr(ciclo, "hoy", lambda: date(2026, 11, 27))
    respuesta = client.post(BASE, json={**PAYLOAD, "idTarjetaReemplazada": 300})
    assert _code(respuesta) == codigo
    assert not conns.inscripciones and not emision and conns.coop.commits == 0


def test_entrega_de_renovacion_cancela_la_anterior(client, monkeypatch):
    capturado = _estado(
        monkeypatch,
        {
            **FILA,
            "estado_actual": "Generada",
            "pin_asignado": True,
            "id_tarjeta_reemplazada": 300,
            "sobre_descargado_en": datetime(2026, 11, 27),
        },
    )
    obtener = repository.obtener_tarjeta
    anterior = {**FILA, "id_tarjeta": 300, "estado_actual": "Activa"}
    monkeypatch.setattr(
        repository,
        "obtener_tarjeta",
        lambda conn, id_, **kw: anterior if id_ == 300 else obtener(conn, id_, **kw),
    )
    respuesta = client.post(
        f"{BASE}/301/estado",
        json={"estado": "Activa", "motivo": "Entrega", "documentoVerificado": True},
    )

    assert respuesta.status_code == 200, respuesta.text
    assert [fila[0] for fila in capturado["transiciones"]] == ["Cancelada", "Activa"]
    assert [(hist[1], hist[2]) for hist in capturado["historiales"]] == [
        (300, "Renovacion"),
        (301, "Activacion"),
    ]


def test_cambio_directo_no_resuelve_tarjeta_inscrita(client, monkeypatch):
    cambio = _estado(monkeypatch, FILA)
    monkeypatch.setattr(aprobacion, "gestionada", lambda *_: True)

    respuesta = client.post(
        f"{BASE}/301/estado", json={"estado": "Anulada", "motivo": "Prueba"}
    )

    assert (respuesta.status_code, _code(respuesta)) == (409, "APROBACION_REQUERIDA")
    assert not cambio["historiales"]


def test_emitir_guarda_mascara_y_hash_que_corresponden_a_un_pan_luhn(client, emision):
    client.post(BASE, json=PAYLOAD)

    datos = emision["tarjeta"]
    assert len(datos["mascara"]) == 19
    assert datos["mascara"].startswith("5000 00** **** ")
    assert len(datos["hash_pan"]) == 32
    assert datos["version_huella"] == 1
    assert datos["referencia_huella"] == "SIM-PAN-HMAC-01"
    assert datos["token"].startswith("tok_")
    assert not any(
        isinstance(v, str) and v.isdigit() and len(v) >= 13 for v in datos.values()
    )


def test_emitir_custodia_el_pan_cifrado_y_coincide_con_hash_y_mascara(
    client, conns, emision, seg
):
    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 201
    cifrado, referencia, version = seg.pans[301]
    assert version == 1
    pan = HSM.descifrar_pan(cifrado, referencia, 301)
    datos = emision["tarjeta"]
    assert HSM.huella_pan(pan) == datos["hash_pan"]
    assert service._enmascarar(pan) == datos["mascara"]
    assert pan.encode() not in cifrado
    # SeguridadDB (PAN) se confirma antes que CooperativaDB (tarjeta)
    assert conns.seg.commits == 1 and conns.coop.commits == 1


def test_emitir_no_expone_el_pan_en_respuesta_ni_logs(client, emision, seg, caplog):
    caplog.set_level(logging.DEBUG)

    r = client.post(BASE, json=PAYLOAD)

    cifrado, referencia, _ = seg.pans[301]
    pan = HSM.descifrar_pan(cifrado, referencia, 301)
    assert pan not in r.text and pan not in caplog.text


def test_emitir_sin_hsm_503_sin_crear_nada(client, conns, emision, seg, monkeypatch):
    def sin_hsm():
        raise HsmNoDisponible("x")

    monkeypatch.setattr(service, "obtener_hsm", sin_hsm)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 503 and _code(r) == "PAN_NO_DISPONIBLE"
    assert "tarjeta" not in emision and seg.pans == {}
    assert conns.coop.commits == 0


def test_emitir_fallo_al_custodiar_revierte_la_tarjeta(
    client, conns, emision, seg, monkeypatch
):
    def falla(*_a):
        raise DBAPIError("INSERT x", {}, Exception("caida"))

    monkeypatch.setattr(repository, "guardar_pan_seguro", falla)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 500
    assert conns.coop.commits == 0 and conns.coop.rollbacks >= 1


def test_emitir_si_falla_cooperativa_se_borra_el_pan_custodiado(
    client, conns, emision, seg
):
    conns.coop.falla_commit = DBAPIError("COMMIT", {}, Exception("caida"))

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 500
    # Sin tarjeta confirmada no queda PAN huérfano
    assert seg.pans == {}


def test_pan_generado_cumple_luhn_y_longitud():
    pan = service._generar_pan("500000")
    total = 0
    for i, c in enumerate(reversed(pan)):
        d = int(c) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    assert len(pan) == 16 and pan.startswith("500000") and total % 10 == 0


def test_emitir_cuenta_inexistente_422(client, conns, emision, monkeypatch):
    monkeypatch.setattr(repository, "obtener_cuenta", lambda c, i: None)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "CUENTA_NO_ENCONTRADA"
    assert conns.coop.commits == 0


@pytest.mark.parametrize(
    "cuenta", [{**CUENTA, "estado": "Bloqueada"}, {**CUENTA, "estado": "Cerrada"}]
)
def test_emitir_cuenta_no_activa_409(client, conns, emision, monkeypatch, cuenta):
    monkeypatch.setattr(repository, "obtener_cuenta", lambda c, i: cuenta)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 409 and _code(r) == "CUENTA_NO_ACTIVA"
    assert conns.coop.rollbacks == 1 and conns.coop.commits == 0


def test_emitir_producto_inexistente_422(client, emision, monkeypatch):
    monkeypatch.setattr(repository, "obtener_producto", lambda c, i: None)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "PRODUCTO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    "producto",
    [
        {"tipo_producto": "Cuenta", "estado": "A"},
        {"tipo_producto": "Tarjeta", "estado": "I"},
    ],
)
def test_emitir_producto_incorrecto_422(client, emision, monkeypatch, producto):
    monkeypatch.setattr(repository, "obtener_producto", lambda c, i: producto)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "PRODUCTO_NO_ES_TARJETA"


def test_emitir_usa_el_subproducto_elegido(client, emision, monkeypatch):
    recibido = {}

    def subproducto(_c, id_producto, id_sub_producto):
        recibido.update(producto=id_producto, sub=id_sub_producto)
        return {
            **SUBPRODUCTO,
            "id_sub_producto": 6,
            "codigo_sub_producto": "TDB002-MC",
            "codigo_bin": "510000",
        }

    monkeypatch.setattr(repository, "obtener_subproducto_con_bin", subproducto)

    r = client.post(BASE, json={**PAYLOAD, "idSubProducto": 6})

    assert r.status_code == 201
    assert recibido == {"producto": 4, "sub": 6}
    assert emision["tarjeta"]["id_sub_producto"] == 6
    assert emision["tarjeta"]["id_bin"] == 1


def test_emitir_sin_lo_que_exige_el_producto_409(client, emision, monkeypatch):
    def exigir(_conn, _cliente, sub_producto, _fecha):
        assert sub_producto == PAYLOAD["idSubProducto"]
        raise HTTPException(409, {"code": "REQUISITOS_PRODUCTO_PENDIENTES"})

    monkeypatch.setattr(service.requisitos_producto, "exigir", exigir)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 409 and _code(r) == "REQUISITOS_PRODUCTO_PENDIENTES"
    assert "tarjeta" not in emision


def test_emitir_subproducto_inexistente_o_de_otro_producto_422(
    client, emision, monkeypatch
):
    monkeypatch.setattr(repository, "obtener_subproducto_con_bin", lambda c, i, s: None)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "SUBPRODUCTO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    "cambio",
    [{"estado": "I"}, {"id_bin": None, "estado_bin": None}, {"estado_bin": "I"}],
)
def test_emitir_subproducto_sin_bin_activo_422(client, emision, monkeypatch, cambio):
    monkeypatch.setattr(
        repository,
        "obtener_subproducto_con_bin",
        lambda c, i, s: {**SUBPRODUCTO, **cambio},
    )

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "BIN_INVALIDO"


@pytest.mark.parametrize(
    ("tipo", "codigo", "esperado"),
    [
        ("Credito", "TDB001-MC", "SOLO_DEBITO"),
        ("Debito", "TCR001-MC", "TIPO_TARJETA_NO_COINCIDE"),
        ("Debito", "XYZ001", "TIPO_TARJETA_NO_COINCIDE"),
    ],
)
def test_emitir_tipo_que_no_corresponde_al_subproducto_422(
    client, conns, emision, monkeypatch, tipo, codigo, esperado
):
    monkeypatch.setattr(
        repository,
        "obtener_subproducto_con_bin",
        lambda c, i, s: {**SUBPRODUCTO, "codigo_sub_producto": codigo},
    )

    r = client.post(BASE, json={**PAYLOAD, "tipoTarjeta": tipo})

    assert r.status_code == 422 and _code(r) == esperado
    assert "tarjeta" not in emision and conns.coop.commits == 0


@pytest.mark.parametrize(("largo", "status"), [(26, 201), (27, 400)])
def test_emitir_nombre_impreso_hasta_26_caracteres(client, emision, largo, status):
    r = client.post(BASE, json={**PAYLOAD, "nombreTarjeta": "A" * largo})

    assert r.status_code == status


def test_emitir_sin_subproducto_400(client, emision):
    cuerpo = {k: v for k, v in PAYLOAD.items() if k != "idSubProducto"}

    assert client.post(BASE, json=cuerpo).status_code == 400


def _error_db(mensaje: str) -> DBAPIError:
    return DBAPIError("SELECT 1", {"p": "SECRETO"}, Exception(mensaje))


def test_emitir_bin_distinto_en_trigger_422(client, conns, emision, monkeypatch):
    def falla(*_a):
        raise _error_db("[SQL Server]El BIN debe coincidir (52004) (SQLExecDirectW)")

    monkeypatch.setattr(repository, "insertar_tarjeta", falla)

    r = client.post(BASE, json=PAYLOAD)

    assert r.status_code == 422 and _code(r) == "BIN_INVALIDO"
    assert conns.coop.rollbacks == 1


@pytest.mark.parametrize(
    ("extra", "titular"),
    [
        ({"esExtension": True}, None),
        (
            {"esExtension": True, "idTarjetaTitular": 9},
            {"id_cuenta": 99, "es_extension": False, "estado": "Activa"},
        ),
        (
            {"esExtension": True, "idTarjetaTitular": 9},
            {"id_cuenta": 4, "es_extension": True, "estado": "Activa"},
        ),
        (
            {"esExtension": True, "idTarjetaTitular": 9},
            {"id_cuenta": 4, "es_extension": False, "estado": "Cancelada"},
        ),
        ({"esExtension": False, "idTarjetaTitular": 9}, None),
    ],
)
def test_emitir_extension_sin_titular_valido_422(
    client, emision, monkeypatch, extra, titular
):
    monkeypatch.setattr(repository, "obtener_titular", lambda c, i: titular)

    r = client.post(BASE, json={**PAYLOAD, **extra})

    assert r.status_code == 422 and _code(r) == "EXTENSION_REQUIERE_TITULAR"


def test_emitir_extension_con_titular_inexistente_422(client, emision, monkeypatch):
    monkeypatch.setattr(repository, "obtener_titular", lambda c, i: None)

    r = client.post(BASE, json={**PAYLOAD, "esExtension": True, "idTarjetaTitular": 9})

    assert r.status_code == 422 and _code(r) == "TARJETA_TITULAR_NO_ENCONTRADA"


def test_emitir_extension_valida_201(client, emision, monkeypatch):
    monkeypatch.setattr(
        repository,
        "obtener_titular",
        lambda c, i: {"id_cuenta": 4, "es_extension": False, "estado": "Activa"},
    )

    r = client.post(BASE, json={**PAYLOAD, "esExtension": True, "idTarjetaTitular": 9})

    assert r.status_code == 201
    assert emision["tarjeta"]["id_titular"] == 9


def test_emitir_con_envio_crea_envio(client, emision):
    r = client.post(
        BASE,
        json={
            **PAYLOAD,
            "requiereEnvio": True,
            "direccionEnvio": "Av. Amazonas 123",
            "idCiudadEnvio": 1,
        },
    )

    assert r.status_code == 201
    assert emision["envio"][2:] == (4, "Av. Amazonas 123", 1)


def test_emitir_envio_sin_direccion_422(client, emision):
    r = client.post(BASE, json={**PAYLOAD, "requiereEnvio": True})

    assert r.status_code == 422 and _code(r) == "DIRECCION_ENVIO_REQUERIDA"


def test_emitir_envio_ciudad_inexistente_422(client, emision, monkeypatch):
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, i: False)

    r = client.post(
        BASE,
        json={
            **PAYLOAD,
            "requiereEnvio": True,
            "direccionEnvio": "Av. 1",
            "idCiudadEnvio": 99,
        },
    )

    assert r.status_code == 422 and _code(r) == "CIUDAD_NO_ENCONTRADA"


@pytest.mark.parametrize(
    "cambio",
    [
        {"estado": "Activa"},  # no está en el contrato
        {"tipoTarjeta": "Prepago"},
        {"nombreTarjeta": ""},
        {"nombreTarjeta": "<script>alert(1)</script>"},
        {"nombreTarjeta": "A" * 51},
        {"idCuenta": "4"},
        {"idCuenta": 2_147_483_648},
        {"idCuenta": -1},
        {"direccionEnvio": "linea\r\ninyectada"},
    ],
)
def test_emitir_body_invalido_400(client, cambio):
    assert client.post(BASE, json={**PAYLOAD, **cambio}).status_code == 400


# TAR-02


def _lista(monkeypatch):
    llamada: dict[str, Any] = {}

    def listar(_c, *args):
        llamada["args"] = args
        return [FILA], 1

    monkeypatch.setattr(repository, "listar_tarjetas", listar)
    return llamada


def test_buscar_200_sin_token_ni_pin(client, monkeypatch):
    llamada = _lista(monkeypatch)

    r = client.get(
        BASE, params={"idCliente": 4, "estado": "Generada", "sort": "fechaEmision,asc"}
    )

    assert r.status_code == 200
    cuerpo = r.json()
    assert (cuerpo["page"], cuerpo["pageSize"], cuerpo["total"]) == (1, 20, 1)
    item = cuerpo["items"][0]
    assert item["numeroEnmascarado"] == FILA["numero_enmascarado"]
    assert "tokenTarjeta" not in item
    assert "pinAsignado" not in item
    assert item["esExtension"] is False and item["idTarjetaTitular"] is None
    assert llamada["args"] == (4, None, "Generada", "fechaEmision", "asc", 1, 20, None)


@pytest.mark.parametrize(("valor", "esperado"), [("false", False), ("true", True)])
def test_buscar_filtra_por_extension(client, monkeypatch, valor, esperado):
    llamada = _lista(monkeypatch)

    r = client.get(BASE, params={"idCuenta": 4, "esExtension": valor})

    assert r.status_code == 200
    assert llamada["args"][-1] is esperado


@pytest.mark.parametrize(
    "params",
    [
        {"pageSize": 101},
        {"pageSize": 0},
        {"page": 0},
        {"estado": "NoExiste"},
        {"idCliente": "abc"},
        {"esExtension": "quizas"},
    ],
)
def test_buscar_filtros_invalidos_400(client, params):
    assert client.get(BASE, params=params).status_code == 400


@pytest.mark.parametrize(
    "sort",
    ["IdTarjeta;DROP TABLE x", "hashNumeroTarjeta,asc", "idTarjeta,sideways"],
)
def test_buscar_sort_fuera_de_lista_400(client, sort):
    r = client.get(BASE, params={"sort": sort})

    assert r.status_code == 400 and _code(r) == "SORT_INVALIDO"


@pytest.mark.parametrize("query", ["page=1&page=2", "otro=1"])
def test_buscar_parametros_ambiguos_400(client, query):
    r = client.get(f"{BASE}?{query}")

    assert r.status_code == 400 and _code(r) == "PARAMETRO_INVALIDO"


# TAR-03


def test_detalle_200_enmascarado(client, monkeypatch):
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda c, i, **k: FILA)

    r = client.get(f"{BASE}/301")

    assert r.status_code == 200
    assert r.json()["numeroEnmascarado"] == FILA["numero_enmascarado"]
    assert r.json()["fechaExpiracion"] == "2031-11-01"


def test_detalle_inexistente_404(client, monkeypatch):
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda c, i, **k: None)

    r = client.get(f"{BASE}/999")

    assert r.status_code == 404 and _code(r) == "TARJETA_NO_ENCONTRADA"


@pytest.mark.parametrize("valor", ["abc", "0", "2147483648"])
def test_detalle_id_invalido_400(client, valor):
    assert client.get(f"{BASE}/{valor}").status_code == 400


# TAR-04


def _estado(monkeypatch, fila, transicion=True):
    capturado: dict[str, Any] = {"historiales": []}

    def obtener(c, i, **k):
        if fila is None or "estado" not in capturado:
            return fila
        pin = fila["pin_asignado"] or any(
            marcas.get("pin_asignado") for _, marcas in capturado["transiciones"]
        )
        return {**fila, "estado_actual": capturado["estado"], "pin_asignado": pin}

    monkeypatch.setattr(repository, "obtener_tarjeta", obtener)
    monkeypatch.setattr(repository, "existe_transicion", lambda c, o, d: transicion)

    def actualizar(_c, _i, estado, **marcas):
        capturado.setdefault("transiciones", []).append((estado, marcas))
        capturado["estado"] = estado
        capturado["marcas"] = marcas

    def historial(*a):
        capturado["historial"] = a
        capturado["historiales"].append(a)

    monkeypatch.setattr(repository, "actualizar_estado", actualizar)
    monkeypatch.setattr(repository, "insertar_historial", historial)
    return capturado


@pytest.mark.parametrize(
    ("anterior", "destino", "evento", "marcas"),
    [
        ("Solicitada", "Anulada", "Anulacion", {"resolucion": True}),
        ("Aprobada", "Generada", "CambioEstado", {"emision": True}),
        ("Activa", "Bloqueada", "Bloqueo", {}),
        ("Bloqueada", "Activa", "Desbloqueo", {}),
        ("Generada", "Anulada", "Anulacion", {}),
        ("Activa", "Cancelada", "CambioEstado", {}),
        ("Activa", "Vencida", "CambioEstado", {}),
        ("Vencida", "Cerrada", "CambioEstado", {}),
    ],
)
def test_estado_valido_200_registra_historial_y_fechas(
    client, conns, monkeypatch, anterior, destino, evento, marcas
):
    capturado = _estado(
        monkeypatch, {**FILA, "estado_actual": anterior, "pin_asignado": True}
    )

    r = client.post(
        f"{BASE}/301/estado",
        json={
            "estado": destino,
            "motivo": " Motivo ",
            **({"codigoMotivo": "PEDIDO_CLIENTE"} if destino == "Bloqueada" else {}),
        },
    )

    assert r.status_code == 200
    assert capturado["estado"] == destino
    esperado = {
        "resolucion": False,
        "emision": False,
        "entrega": False,
        "motivo": "PEDIDO_CLIENTE" if destino == "Bloqueada" else None,
    }
    assert capturado["marcas"] == {**esperado, **marcas}
    assert capturado["historial"][2:6] == (evento, anterior, destino, "Motivo")
    # ip_cliente: "testclient" no es una IP válida (ASVS 4.1.3)
    assert capturado["historial"][7] == "desconocida"
    assert conns.coop.commits == 1 and conns.seg.commits == 0


def test_bloqueo_rechaza_motivo_fuera_de_vigencia(client, conns, monkeypatch):
    capturado = _estado(monkeypatch, {**FILA, "estado_actual": "Activa"})
    monkeypatch.setattr(repository, "motivos_estado_vigentes", lambda *_: [])

    r = client.post(
        f"{BASE}/301/estado",
        json={
            "estado": "Bloqueada",
            "motivo": "Motivo",
            "codigoMotivo": "PEDIDO_CLIENTE",
        },
    )

    assert r.status_code == 422 and _code(r) == "MOTIVO_INVALIDO"
    assert "estado" not in capturado and conns.coop.commits == 0


def test_aprobar_genera_pin_automatico_sin_exponerlo(
    client, conns, monkeypatch, seg, caplog
):
    capturado = _estado(monkeypatch, FILA)
    seg.custodiar()
    caplog.set_level(logging.DEBUG)

    r = client.post(
        f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "Aprobada"}
    )

    assert r.status_code == 200
    assert r.json()["estadoActual"] == "Generada"
    assert capturado["transiciones"][0] == (
        "Aprobada",
        {"resolucion": True, "pin_asignado": True},
    )
    assert capturado["marcas"]["emision"]
    fila = seg.pin()
    assert fila["estado"] == "Activo" and fila["requiere_cambio"]
    # El Offset verifica un PIN no trivial que eligió el HSM, y solo ese
    pin = pin_generado(seg)
    assert not es_pin_debil(pin)
    assert pin_valido(seg, pin)
    assert not pin_valido(seg, f"{(int(pin) + 1) % 10000:04d}")
    eventos = [h[2] for h in capturado["historiales"]]
    assert eventos == ["CambioEstado", "CambioPin"]
    assert capturado["historiales"][1][5] == "PIN generado automáticamente"
    for secreto in (pin, fila["offset"], PAN):
        assert secreto not in r.text and secreto not in caplog.text
        assert secreto not in str(capturado["historiales"])
    # SeguridadDB confirma el Offset antes que CooperativaDB el estado
    assert conns.seg.commits == 1 and conns.coop.commits == 1


def test_aprobar_sin_pan_custodiado_503_sin_cambiar_estado(client, conns, monkeypatch):
    capturado = _estado(monkeypatch, FILA)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 503 and _code(r) == "PAN_NO_DISPONIBLE"
    assert "estado" not in capturado and conns.coop.commits == 0


def test_aprobar_sin_hsm_503_sin_cambiar_estado(client, conns, monkeypatch, seg):
    capturado = _estado(monkeypatch, FILA)
    seg.custodiar()

    def sin_hsm():
        raise HsmNoDisponible("x")

    monkeypatch.setattr(service, "obtener_hsm", sin_hsm)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 503 and _code(r) == "HSM_NO_DISPONIBLE"
    assert "estado" not in capturado and seg.pines == {}


def test_aprobar_si_falla_cooperativa_la_tarjeta_sigue_solicitada_y_se_reintenta(
    client, conns, monkeypatch, seg
):
    capturado = _estado(monkeypatch, FILA)
    seg.custodiar()
    conns.coop.falla_commit = DBAPIError("COMMIT", {}, Exception("caida"))

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 503 and _code(r) == "PIN_ASIGNACION_NO_CONFIRMADA"
    assert conns.coop.rollbacks == 1
    primer_offset = seg.pin()["offset"]

    conns.coop.falla_commit = None
    capturado.clear()
    capturado["historiales"] = []
    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 200
    # El reintento genera un PIN nuevo que reemplaza al anterior
    assert pin_valido(seg, pin_generado(seg))
    assert len(primer_offset) == 4


def test_generada_a_activa_exige_documento(client, conns, monkeypatch):
    capturado = _estado(
        monkeypatch, {**FILA, "estado_actual": "Generada", "pin_asignado": True}
    )

    r = client.post(f"{BASE}/301/estado", json={"estado": "Activa", "motivo": "x"})

    assert r.status_code == 422 and _code(r) == "DOCUMENTO_REQUERIDO"
    assert "estado" not in capturado and conns.coop.commits == 0


def test_e610_impide_autoaprobacion(client, monkeypatch, seg):
    capturado = _estado(monkeypatch, {**FILA, "creado_por": 1})
    seg.custodiar()

    respuesta = client.post(
        f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "prueba"}
    )

    assert (
        respuesta.status_code == 403
        and _code(respuesta) == "AUTOAPROBACION_NO_PERMITIDA"
    )
    assert "estado" not in capturado and not seg.pines


@pytest.mark.parametrize(
    ("rol", "bloqueador", "codigo"),
    [
        ("ADMIN", 2, None),
        ("ADMIN", 1, "AUTOAPROBACION_NO_PERMITIDA"),
        ("SUPERVISOR", 1, "AUTOAPROBACION_NO_PERMITIDA"),
        ("SUPERVISOR", 2, None),
    ],
)
def test_desbloqueo_usa_funcion_y_segunda_persona(
    client, monkeypatch, rol, bloqueador, codigo
):
    capturado = _estado(
        monkeypatch,
        {
            **FILA,
            "estado_actual": "Bloqueada",
            "pin_asignado": True,
            "motivo_estado": "PEDIDO_CLIENTE",
        },
    )
    monkeypatch.setattr(
        repository,
        "ultimo_bloqueo",
        lambda *_: {"realizado_por": bloqueador, "bloqueo_pin": False},
    )
    simular_sesion(app, replace(usuario_con_roles(rol), permisos=()))
    respuesta = client.post(
        f"{BASE}/301/estado", json={"estado": "Activa", "motivo": "Revisión aprobada"}
    )
    if codigo:
        assert respuesta.status_code == 403 and _code(respuesta) == codigo
        assert "estado" not in capturado
    else:
        assert respuesta.status_code == 200, respuesta.text
        assert capturado["estado"] == "Activa"


def test_e610_cuenta_con_principal_viva_rechaza_otra(client, emision, monkeypatch):
    monkeypatch.setattr(repository, "principal_viva", lambda *_a: True)

    respuesta = client.post(BASE, json=PAYLOAD)

    assert (
        respuesta.status_code == 409 and _code(respuesta) == "TARJETA_PRINCIPAL_VIGENTE"
    )
    assert "tarjeta" not in emision


def test_e610_certificados_no_admiten_tarjetas(client, emision, monkeypatch):
    monkeypatch.setattr(
        repository,
        "obtener_cuenta",
        lambda *_a: {**CUENTA, "codigo_tipo_producto": "CERTIFICADO_APORTACION"},
    )

    respuesta = client.post(BASE, json=PAYLOAD)

    assert (
        respuesta.status_code == 422 and _code(respuesta) == "CUENTA_NO_ADMITE_TARJETA"
    )
    assert "tarjeta" not in emision


@pytest.mark.parametrize("motivo", ["PERDIDA", "ROBO"])
def test_e610_perdida_o_robo_requieren_reposicion(client, monkeypatch, motivo):
    _estado(
        monkeypatch, {**FILA, "estado_actual": "Bloqueada", "motivo_estado": motivo}
    )

    respuesta = client.post(
        f"{BASE}/301/estado", json={"estado": "Activa", "motivo": "prueba"}
    )

    assert respuesta.status_code == 409 and _code(respuesta) == "REPOSICION_REQUERIDA"


def test_e610_entrega_verificada_activa_tarjeta(client, monkeypatch):
    capturado = _estado(
        monkeypatch,
        {
            **FILA,
            "estado_actual": "Generada",
            "pin_asignado": True,
            "sobre_descargado_en": datetime(2026, 11, 25, 15),
        },
    )
    cuerpo = {"estado": "Activa", "motivo": "Entrega", "documentoVerificado": True}

    respuesta = client.post(f"{BASE}/301/estado", json=cuerpo)

    assert respuesta.status_code == 200 and respuesta.json()["estadoActual"] == "Activa"
    assert capturado["marcas"]["entrega"]


def test_tar08_registra_el_despacho_y_conserva_fecha_al_repetir(client, monkeypatch):
    _estado(
        monkeypatch,
        {**FILA, "estado_actual": "Generada", "id_agencia": CUENTA["id_agencia"]},
    )
    envio: dict[str, str | datetime | None] = {
        "codigo_seguimiento": None,
        "despachado_en": None,
    }
    monkeypatch.setattr(repository, "obtener_envio", lambda *_a: dict(envio))
    llamados = []

    def guardar(_conn, _id, codigo):
        llamados.append(codigo)
        envio.update(
            codigo_seguimiento=codigo, despachado_en=datetime(2026, 11, 25, 15)
        )

    monkeypatch.setattr(repository, "registrar_despacho", guardar)
    ruta = f"{BASE}/301/envio"
    cuerpo = {"codigoSeguimiento": "GUIA-123"}
    respuesta = client.patch(ruta, json=cuerpo)
    repetida = client.patch(ruta, json=cuerpo)

    assert respuesta.status_code == repetida.status_code == 200
    assert (
        respuesta.json()
        == repetida.json()
        == {
            "idTarjeta": 301,
            "estadoEnvio": "Despachado",
            "codigoSeguimiento": "GUIA-123",
            "despachadoEn": "2026-11-25T15:00:00Z",
        }
    )
    assert llamados == ["GUIA-123"]


def test_estado_transicion_invalida_409(client, conns, monkeypatch):
    capturado = _estado(monkeypatch, FILA, transicion=False)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Bloqueada", "motivo": "x"})

    assert r.status_code == 409 and _code(r) == "TRANSICION_INVALIDA"
    assert "estado" not in capturado and conns.coop.commits == 0


def test_reactivar_sin_pin_409(client, monkeypatch):
    capturado = _estado(monkeypatch, {**FILA, "estado_actual": "Bloqueada"})

    r = client.post(f"{BASE}/301/estado", json={"estado": "Activa", "motivo": "x"})

    assert r.status_code == 409 and _code(r) == "PIN_NO_ASIGNADO"
    assert "estado" not in capturado


def test_estado_inexistente_404(client, monkeypatch):
    _estado(monkeypatch, None)

    r = client.post(f"{BASE}/9/estado", json={"estado": "Activa", "motivo": "x"})

    assert r.status_code == 404


def test_estado_trigger_52005_409_sin_filtrar_sql(client, conns, monkeypatch):
    _estado(monkeypatch, {**FILA, "estado_actual": "Bloqueada", "pin_asignado": True})

    def falla(*_a, **_k):
        raise _error_db("[SQL Server]Cambio no permitido (52005) (SQLExecDirectW)")

    monkeypatch.setattr(repository, "actualizar_estado", falla)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Activa", "motivo": "x"})

    assert r.status_code == 409 and _code(r) == "TRANSICION_INVALIDA"
    assert "SQL" not in r.text and "SECRETO" not in r.text
    assert conns.coop.rollbacks == 1


@pytest.mark.parametrize(
    "body",
    [
        {"estado": "Activa"},
        {"estado": "Activa", "motivo": "   "},
        # Solicitada solo es el estado inicial; los demás ya no existen
        {"estado": "Solicitada", "motivo": "x"},
        {"estado": "EnRevision", "motivo": "x"},
        {"estado": "Rechazada", "motivo": "x"},
        {"estado": "Pendiente", "motivo": "x"},
        {"estado": "Activa", "motivo": "x" * 501},
        {"estado": "Activa", "motivo": "x", "pinAsignado": True},
    ],
)
def test_estado_body_invalido_400(client, body):
    assert client.post(f"{BASE}/301/estado", json=body).status_code == 400


# TAR-05


def _pin(monkeypatch, seg, fila=None, custodiar=True):
    capturado: dict[str, Any] = {"marcado": False}
    fila = {**FILA, "estado_actual": "Activa", "pin_asignado": True} | (fila or {})
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda c, i, **k: fila)
    monkeypatch.setattr(
        repository,
        "marcar_pin_asignado",
        lambda c, i: capturado.__setitem__("marcado", True),
    )
    monkeypatch.setattr(
        repository,
        "insertar_historial",
        lambda *a: capturado.__setitem__("historial", a),
    )
    if custodiar:
        seg.custodiar()
    return capturado


@pytest.mark.parametrize(("tipo", "temporal"), [("Debito", True), ("Credito", False)])
def test_regenerar_pin_204_reemplaza_offset_y_desbloquea(
    client, conns, monkeypatch, seg, tipo, temporal, dependencias_e610
):
    capturado = _pin(monkeypatch, seg, {"tipo_tarjeta": tipo})
    seg.pines[301] = {
        "offset": "1111",
        "pvk": "x",
        "requiere_cambio": False,
        "estado": "Bloqueado",
        "intentos": 3,
    }

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 204 and r.content == b""
    fila = seg.pin()
    assert fila["offset"] != "1111" and fila["estado"] == "Activo"
    assert fila["intentos"] == 0 and fila["requiere_cambio"] is temporal
    assert pin_valido(seg, pin_generado(seg))
    assert capturado["marcado"]
    assert capturado["historial"][2] == "CambioPin"
    assert capturado["historial"][5] == "Regeneración de PIN"
    assert conns.seg.commits == 1 and conns.coop.commits == 1
    assert dependencias_e610.avisos == [301]


@pytest.mark.parametrize(
    "estado", ["Aprobada", "Generada", "Activa", "Inactiva", "Bloqueada"]
)
def test_regenerar_pin_en_estados_permitidos(client, monkeypatch, seg, estado):
    _pin(monkeypatch, seg, {"estado_actual": estado})

    assert client.post(f"{BASE}/301/pin").status_code == 204


@pytest.mark.parametrize(
    "estado", ["Solicitada", "Cancelada", "Anulada", "Vencida", "Cerrada"]
)
def test_regenerar_pin_estado_no_permitido_409(
    client, conns, monkeypatch, seg, estado, dependencias_e610
):
    _pin(monkeypatch, seg, {"estado_actual": estado})

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 409 and _code(r) == "PIN_NO_PERMITIDO"
    assert seg.pines == {} and conns.coop.commits == 0
    assert not dependencias_e610.avisos


def test_regenerar_pin_tarjeta_inexistente_404(client, monkeypatch, seg):
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda c, i, **k: None)

    assert client.post(f"{BASE}/9/pin").status_code == 404


@pytest.mark.parametrize(
    "contenido",
    [
        b'{"pin": "7392"}',
        b'{"encryptedPinBlock": "00112233445566778899AABBCCDDEEFF", "keyReference": "k"}',
        b"{}",
        b"7392",
    ],
)
def test_regenerar_pin_con_body_400_nunca_repite_el_valor(
    client, monkeypatch, seg, contenido
):
    _pin(monkeypatch, seg)

    r = client.post(
        f"{BASE}/301/pin",
        content=contenido,
        headers={"content-type": "application/json"},
    )

    assert r.status_code == 400 and _code(r) == "DATOS_INVALIDOS"
    assert "7392" not in r.text and "0011223344" not in r.text
    assert seg.pines == {}


def test_regenerar_pin_sin_pan_custodiado_503(client, monkeypatch, seg):
    _pin(monkeypatch, seg, custodiar=False)

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 503 and _code(r) == "PAN_NO_DISPONIBLE"


def test_regenerar_pin_sin_hsm_503(client, monkeypatch, seg):
    _pin(monkeypatch, seg)

    def sin_hsm():
        raise HsmNoDisponible("x")

    monkeypatch.setattr(service, "obtener_hsm", sin_hsm)

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 503 and _code(r) == "HSM_NO_DISPONIBLE"
    assert seg.pines == {}


def test_regenerar_pin_falla_cooperativa_503_pero_el_pin_nuevo_rige(
    client, conns, monkeypatch, seg
):
    _pin(monkeypatch, seg)
    conns.coop.falla_commit = DBAPIError("COMMIT", {}, Exception("caida"))

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 503 and _code(r) == "PIN_ASIGNACION_NO_CONFIRMADA"
    assert conns.seg.commits == 1 and conns.coop.rollbacks == 1
    assert pin_valido(seg, pin_generado(seg))
    assert "Requiere reconciliación" in r.json()["detail"]


@pytest.mark.parametrize("aprobar", [True, False])
def test_asignacion_pin_limita_ambas_bases_y_restaura(
    client, conns, monkeypatch, seg, aprobar
):
    if aprobar:
        _estado(monkeypatch, FILA)
        seg.custodiar()
    else:
        _pin(monkeypatch, seg)
    original = repository.obtener_tarjeta
    guardar = repository.guardar_pin_generado

    def leer(conn, *args, **kwargs):
        driver = conn.connection.driver_connection
        assert (driver.timeout, driver.lock_timeout) == (15, 5000)
        return original(conn, *args, **kwargs)

    def asignar(conn, *args, **kwargs):
        for conexion in (conns.coop, conn):
            driver = conexion.connection.driver_connection
            assert (driver.timeout, driver.lock_timeout) == (15, 5000)
        return guardar(conn, *args, **kwargs)

    monkeypatch.setattr(repository, "obtener_tarjeta", leer)
    monkeypatch.setattr(repository, "guardar_pin_generado", asignar)
    respuesta = (
        client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "lab"})
        if aprobar
        else client.post(f"{BASE}/301/pin")
    )
    assert respuesta.status_code == (200 if aprobar else 204)
    for conexion in (conns.coop, conns.seg):
        driver = conexion.connection.driver_connection
        assert (driver.timeout, driver.lock_timeout) == (0, -1)


@pytest.mark.parametrize("aprobar", [True, False])
def test_asignacion_pin_timeout_tarjeta_no_llega_a_seguridad(
    client, conns, monkeypatch, aprobar
):
    def bloqueada(*args, **kwargs):
        raise DBAPIError("lab", {}, Exception("lock (1222) (SQLExecDirectW)"))

    monkeypatch.setattr(repository, "obtener_tarjeta", bloqueada)
    respuesta = (
        client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "lab"})
        if aprobar
        else client.post(f"{BASE}/301/pin")
    )
    assert respuesta.status_code == 503
    assert _code(respuesta) == "PIN_ASIGNACION_NO_CONFIRMADA"
    assert conns.coop.rollbacks >= 1
    assert conns.coop.commits == conns.seg.commits == 0


def test_regenerar_pin_ni_pin_ni_offset_aparecen_en_logs(
    client, monkeypatch, seg, caplog
):
    _pin(monkeypatch, seg)
    caplog.set_level(logging.DEBUG)

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 204
    for secreto in (pin_generado(seg), seg.pin()["offset"], PAN):
        assert secreto not in caplog.text and secreto not in r.text


def test_regenerar_pin_fallo_de_bd_revierte_ambas_y_no_filtra_nada(
    client, conns, monkeypatch, seg, caplog
):
    _pin(monkeypatch, seg)
    caplog.set_level(logging.DEBUG)

    def falla(*_a, **_k):
        raise DBAPIError("UPDATE x", {"offset": "SECRETO"}, Exception("caida"))

    monkeypatch.setattr(repository, "guardar_pin_generado", falla)

    r = client.post(f"{BASE}/301/pin")

    assert r.status_code == 503 and _code(r) == "PIN_ASIGNACION_NO_CONFIRMADA"
    assert conns.coop.rollbacks >= 1 and conns.seg.rollbacks >= 1
    assert conns.coop.commits == 0 and conns.seg.commits == 0
    for texto in (r.text, caplog.text):
        assert "SECRETO" not in texto and "UPDATE" not in texto


@pytest.mark.parametrize("pin", ["1235", "2580", "1212", "7392", "0001"])
def test_pin_no_trivial_es_aceptado(pin):
    assert es_pin_debil(pin) is False


# PIN pad simulado (solo fuera de producción)

PIN_BLOCK = "/api/v1/pruebas/pin-block"


def test_pin_block_prueba_arma_un_bloque_que_verifica_el_offset(
    client, monkeypatch, seg
):
    _pin(monkeypatch, seg)
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    assert client.post(f"{BASE}/301/pin").status_code == 204
    pin = pin_generado(seg)

    r = client.post(PIN_BLOCK, json={"idTarjeta": 301, "pin": pin})

    assert r.status_code == 200
    cuerpo = r.json()
    assert set(cuerpo) == {"encryptedPinBlock", "keyReference"}
    assert pin not in r.text and PAN not in r.text
    # Es el bloque que ATM-01 verifica contra el Offset guardado
    fila = seg.pin()
    assert HSM.verificar_pin(
        cuerpo["encryptedPinBlock"],
        cuerpo["keyReference"],
        PAN,
        fila["offset"],
        fila["pvk"],
    )


def test_pin_block_prueba_tarjeta_inexistente_404(client, monkeypatch, seg):
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: False)

    r = client.post(PIN_BLOCK, json={"idTarjeta": 9, "pin": "7392"})

    assert r.status_code == 404


def test_pin_block_prueba_sin_pan_503(client, monkeypatch, seg):
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)

    r = client.post(PIN_BLOCK, json={"idTarjeta": 301, "pin": "7392"})

    assert r.status_code == 503 and _code(r) == "PAN_NO_DISPONIBLE"


@pytest.mark.parametrize(
    "body",
    [
        {"idTarjeta": 301, "pin": "73"},
        {"idTarjeta": 301, "pin": 7392},
        {"idTarjeta": "301", "pin": "7392"},
        {"idTarjeta": 0, "pin": "7392"},
        {"idTarjeta": True, "pin": "7392"},
        {"pin": "7392"},
        {"idTarjeta": 301, "pin": "7392", "x": 1},
    ],
)
def test_pin_block_prueba_body_invalido_400_sin_repetir_el_pin(client, seg, body):
    r = client.post(PIN_BLOCK, json=body)

    assert r.status_code == 400 and _code(r) == "PIN_INVALIDO"
    assert "7392" not in r.text


def test_pin_block_prueba_no_existe_en_produccion(client, monkeypatch, seg):
    monkeypatch.setattr(
        pruebas_router, "get_settings", lambda: SimpleNamespace(app_env="production")
    )

    r = client.post(PIN_BLOCK, json={"idTarjeta": 301, "pin": "7392"})

    assert r.status_code == 404 and "7392" not in r.text


def test_pin_block_prueba_solo_admin(conns, seg):
    simular_sesion(app, usuario_con_roles("ASESOR", "SUPERVISOR"))

    r = _llamar(conns, "post", PIN_BLOCK, {"idTarjeta": 301, "pin": "7392"})

    assert r.status_code == 403 and _code(r) == "SIN_PERMISO"


# TAR-06

EVENTOS = [
    {
        "id_historial": 2,
        "id_tarjeta": 301,
        "tipo_evento": "Bloqueo",
        "estado_anterior": "Activa",
        "estado_nuevo": "Bloqueada",
        "descripcion": "Extravío",
        "fecha_evento": datetime(2026, 10, 26, 15, 30),
        "realizado_por": 12,
    },
    {
        "id_historial": 1,
        "id_tarjeta": 301,
        "tipo_evento": "CambioPin",
        "estado_anterior": None,
        "estado_nuevo": None,
        "descripcion": "Asignación de PIN inicial",
        "fecha_evento": datetime(2026, 10, 24, 9, 0),
        "realizado_por": 15,
    },
]


def test_historial_200_desc_con_zona_y_sin_datos_internos(client, monkeypatch):
    llamada: dict[str, Any] = {}
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)

    def listar(_c, *args):
        llamada["args"] = args
        return EVENTOS, 2

    monkeypatch.setattr(repository, "listar_historial", listar)

    r = client.get(f"{BASE}/301/historial")

    assert r.status_code == 200
    assert llamada["args"] == (301, None, None, "fechaCambio", "desc", 1, 20)
    bloqueo, pin = r.json()["items"]
    assert bloqueo["estadoNuevo"] == "Bloqueada"
    assert bloqueo["motivo"] == "Extravío"
    assert bloqueo["fechaCambio"] == "2026-10-26T15:30:00-05:00"
    assert pin["resultado"] == "COMPLETADO"
    assert pin["origen"] == "Generacion"
    assert "motivo" not in pin and "estadoNuevo" not in pin
    assert "origen" not in bloqueo
    assert "direccionIP" not in r.text and "idCanal" not in r.text


@pytest.mark.parametrize(
    ("descripcion", "origen"),
    [
        ("PIN generado automáticamente", "Generacion"),
        ("Asignación de PIN inicial", "Generacion"),
        ("Regeneración de PIN", "Regeneracion"),
        ("Cambio de PIN en ATM", "Cliente"),
        ("Texto desconocido", None),
        (None, None),
    ],
)
def test_historial_cambio_pin_indica_quien_fijo_el_pin(
    client, monkeypatch, descripcion, origen
):
    evento = {**EVENTOS[1], "descripcion": descripcion}
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    monkeypatch.setattr(repository, "listar_historial", lambda *a: ([evento], 1))

    r = client.get(f"{BASE}/301/historial")

    assert r.status_code == 200
    (pin,) = r.json()["items"]
    assert pin["resultado"] == "COMPLETADO"
    assert pin.get("origen") == origen
    assert "motivo" not in pin


def test_historial_usa_las_descripciones_que_escriben_tar04_y_tar05():
    # Si cambia el texto que se guarda, TAR-06 dejaría de reconocer el origen
    assert schemas.ORIGEN_PIN[schemas.DESCRIPCION_PIN_GENERADO] == "Generacion"
    assert schemas.ORIGEN_PIN[schemas.DESCRIPCION_PIN_REGENERADO] == "Regeneracion"
    assert schemas.ORIGEN_PIN[schemas.DESCRIPCION_PIN_CLIENTE] == "Cliente"


def test_historial_pasa_el_filtro_de_fechas(client, monkeypatch):
    llamada: dict[str, Any] = {}
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)

    def listar(_c, *args):
        llamada["args"] = args
        return [], 0

    monkeypatch.setattr(repository, "listar_historial", listar)

    r = client.get(
        f"{BASE}/301/historial",
        params={"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-31"},
    )

    assert r.status_code == 200
    assert llamada["args"][1:3] == (date(2026, 10, 1), date(2026, 10, 31))


def test_historial_rango_de_fechas_invertido_400(client):
    r = client.get(
        f"{BASE}/301/historial",
        params={"fechaDesde": "2026-10-31", "fechaHasta": "2026-10-01"},
    )

    assert r.status_code == 400 and _code(r) == "RANGO_FECHAS_INVALIDO"


def test_historial_fecha_mal_formada_400(client):
    r = client.get(f"{BASE}/301/historial", params={"fechaDesde": "ayer"})

    assert r.status_code == 400


def test_historial_tarjeta_inexistente_404(client, monkeypatch):
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: False)

    assert client.get(f"{BASE}/9/historial").status_code == 404


@pytest.mark.parametrize(
    "params", [{"pageSize": 101}, {"page": 0}, {"sort": "DireccionIP,asc"}]
)
def test_historial_parametros_invalidos_400(client, params):
    assert client.get(f"{BASE}/301/historial", params=params).status_code == 400


# Transversales


# Roles de cada tarea TAR (GitHubProject_Files)
_RUTAS_Y_ROLES = [
    ("post", BASE, PAYLOAD, ("ASESOR", "ADMIN")),
    ("get", BASE, None, ("ASESOR", "SUPERVISOR", "ADMIN")),
    ("get", f"{BASE}/1", None, ("ASESOR", "SUPERVISOR", "ADMIN")),
    (
        "post",
        f"{BASE}/1/estado",
        {"estado": "Activa", "motivo": "x"},
        ("ASESOR", "SUPERVISOR", "ADMIN"),
    ),
    ("post", f"{BASE}/1/pin", None, ("ASESOR", "ADMIN")),
    ("get", f"{BASE}/1/historial", None, ("SUPERVISOR", "AUDITOR", "ADMIN")),
]


def _llamar(conns, metodo, ruta, body):
    app.dependency_overrides[cooperativa] = lambda: conns.coop
    app.dependency_overrides[router.seguridad] = lambda: conns.seg
    try:
        return getattr(TestClient(app), metodo)(
            ruta, **({"json": body} if body is not None else {})
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(("metodo", "ruta", "body", "_roles"), _RUTAS_Y_ROLES)
def test_sin_sesion_401_y_se_audita(
    conns, eventos_auditados, metodo, ruta, body, _roles
):
    r = _llamar(conns, metodo, ruta, body)

    assert r.status_code == 401 and _code(r) == "NO_AUTENTICADO"
    assert [e.accion for e in eventos_auditados] == ["ACCESO_DENEGADO"]


@pytest.mark.parametrize(("metodo", "ruta", "body", "roles"), _RUTAS_Y_ROLES)
def test_rol_sin_permiso_403(conns, metodo, ruta, body, roles):
    simular_sesion(app, usuario_con_roles(*(r for r in ROLES if r not in roles)))

    r = _llamar(conns, metodo, ruta, body)

    assert r.status_code == 403 and _code(r) == "SIN_PERMISO"


def test_openapi_documenta_las_seis_rutas_y_el_pin_sin_body():
    rutas = app.openapi()["paths"]

    assert set(rutas[BASE]) == {"post", "get"}
    assert "get" in rutas[f"{BASE}/{{idTarjeta}}"]
    assert "post" in rutas[f"{BASE}/{{idTarjeta}}/estado"]
    assert "get" in rutas[f"{BASE}/{{idTarjeta}}/historial"]
    # TAR-05: el PIN lo genera el HSM; el cliente nunca lo envía
    assert "requestBody" not in rutas[f"{BASE}/{{idTarjeta}}/pin"]["post"]
    assert "/api/v1/pruebas/pin-block" not in rutas


def test_openapi_tar04_trae_un_motivo_de_ejemplo_legible():
    # Sin ejemplo, Swagger arma uno aleatorio desde el patrón y termina en TarjetaHis
    esquema = app.openapi()["components"]["schemas"]["TarjetaEstadoUpdate"]
    assert esquema["properties"]["motivo"]["examples"] == [
        "Solicitud del cliente aprobada"
    ]


# TAR-04 / TAR-05 / TAR-07: sobre de PIN de débito


@pytest.fixture()
def sobres(monkeypatch, tmp_path):
    """Almacén de sobres en una carpeta temporal (como sin MongoDB en desarrollo)."""
    from app.modules.tarjetas.sobre_pin import AlmacenDisco, Cifrador, ServicioSobres

    servicio = ServicioSobres(
        AlmacenDisco(tmp_path),
        Cifrador(bytes(range(32)), id_entidad=1),
        "EnquoCoop",
        "www.coop.com.ec",
        30,
        id_entidad=1,
    )
    monkeypatch.setattr(
        "app.modules.tarjetas.sobre_pin.obtener_servicio", lambda: servicio
    )
    return tmp_path


def _pin_del_sobre(pdf: bytes) -> str:
    from tests.unit.test_sobre_pin import texto_pdf

    encontrado = re.search(r"\((\d) (\d) (\d) (\d)\)", texto_pdf(pdf))
    assert encontrado is not None
    return "".join(encontrado.groups())


def test_aprobar_debito_genera_sobre_con_el_pin_vigente(
    client, monkeypatch, seg, sobres, caplog
):
    _estado(monkeypatch, FILA)
    seg.custodiar()
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    caplog.set_level(logging.DEBUG)

    r = client.post(
        f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "Aprobada"}
    )
    assert r.status_code == 200
    sobre = client.get(f"{BASE}/301/sobre-pin")

    assert sobre.status_code == 200
    assert sobre.headers["content-type"] == "application/pdf"
    assert (
        sobre.headers["content-disposition"]
        == 'attachment; filename="sobre-pin-301.pdf"'
    )
    assert sobre.headers["cache-control"] == "no-store"
    pin = _pin_del_sobre(sobre.content)
    # El PIN impreso es el que verifica el Offset guardado
    assert pin == pin_generado(seg) and pin_valido(seg, pin)
    # Un PIN de 4 dígitos puede coincidir por azar con fechas o ids del texto: se
    # busca como lo imprime el sobre y como campo de la respuesta
    assert " ".join(pin) not in caplog.text
    assert not {"pin", "pinGenerado"} & set(r.json())


def test_sobre_se_entrega_una_sola_vez(client, monkeypatch, seg, sobres):
    _estado(monkeypatch, FILA)
    seg.custodiar()
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "Aprobada"})

    assert client.get(f"{BASE}/301/sobre-pin").status_code == 200
    r = client.get(f"{BASE}/301/sobre-pin")

    assert r.status_code == 409 and _code(r) == "SOBRE_PIN_ENTREGADO"


def test_aprobar_credito_409_sin_generar_sobre(client, monkeypatch, seg, sobres):
    _estado(monkeypatch, {**FILA, "tipo_tarjeta": "Credito"})
    seg.custodiar()
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)

    rechazo = client.post(
        f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "Aprobada"}
    )
    r = client.get(f"{BASE}/301/sobre-pin")

    assert r.status_code == 404 and _code(r) == "SOBRE_PIN_NO_DISPONIBLE"
    assert rechazo.status_code == 409 and 301 not in seg.pines


def test_aprobar_debito_si_no_se_guarda_el_sobre_503_y_no_cambia_nada(
    client, conns, monkeypatch, seg, sobres
):
    from app.modules.tarjetas import sobre_pin

    capturado = _estado(monkeypatch, FILA)
    seg.custodiar()

    def falla(*_a, **_k):
        raise sobre_pin.AlmacenNoDisponible("OSError")

    monkeypatch.setattr(sobre_pin.AlmacenDisco, "guardar", falla)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 503 and _code(r) == "SOBRE_PIN_NO_GUARDADO"
    # Ni el Offset ni el estado: no queda un PIN que nadie conoce
    assert 301 not in seg.pines and "estado" not in capturado
    assert conns.seg.commits == 0 and conns.coop.commits == 0


def test_aprobar_debito_si_falla_el_offset_se_descarta_el_sobre(
    client, conns, monkeypatch, seg, sobres
):
    _estado(monkeypatch, FILA)
    seg.custodiar()
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    conns.seg.falla_commit = DBAPIError("x", {}, Exception("falla"))

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code >= 500
    assert not (sobres / "301.json").exists()


def test_aprobar_debito_sin_almacen_conserva_solicitud(client, monkeypatch, seg):
    capturado = _estado(monkeypatch, FILA)
    seg.custodiar()
    monkeypatch.setattr(service.sobre_pin, "obtener_servicio", lambda: None)

    r = client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    assert r.status_code == 503 and _code(r) == "SOBRE_PIN_NO_GUARDADO"
    assert "estado" not in capturado and 301 not in seg.pines


def test_regenerar_debito_reemplaza_el_sobre(client, monkeypatch, seg, sobres):
    _pin(monkeypatch, seg)
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)

    assert client.post(f"{BASE}/301/pin").status_code == 204
    primero = pin_generado(seg)
    assert client.post(f"{BASE}/301/pin").status_code == 204
    segundo = pin_generado(seg)

    pin = _pin_del_sobre(client.get(f"{BASE}/301/sobre-pin").content)
    assert pin == segundo
    if primero != segundo:
        assert not pin_valido(seg, primero)


def test_sobre_pin_tarjeta_inexistente_404(client, monkeypatch, sobres):
    monkeypatch.setattr(repository, "obtener_tarjeta", lambda *_a, **_k: None)

    r = client.get(f"{BASE}/301/sobre-pin")

    assert r.status_code == 404 and _code(r) == "TARJETA_NO_ENCONTRADA"


def test_sobre_pin_sin_sobre_404(client, monkeypatch, sobres):
    _estado(monkeypatch, {**FILA, "estado_actual": "Generada", "pin_asignado": True})

    r = client.get(f"{BASE}/301/sobre-pin")

    assert r.status_code == 404 and _code(r) == "SOBRE_PIN_NO_DISPONIBLE"


def test_sobre_pin_solo_asesor_supervisor_admin(client):
    simular_sesion(app, usuario_con_roles("CAJERO", "AUDITOR"))

    assert client.get(f"{BASE}/301/sobre-pin").status_code == 403


def test_sobre_pin_parametro_desconocido_400(client):
    assert client.get(f"{BASE}/301/sobre-pin?x=1").status_code == 400


def test_sobre_pin_se_audita_sin_el_pin(
    client, monkeypatch, seg, sobres, eventos_auditados
):
    _estado(monkeypatch, FILA)
    seg.custodiar()
    monkeypatch.setattr(repository, "existe_tarjeta", lambda c, i: True)
    client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "x"})

    client.get(f"{BASE}/301/sobre-pin")

    evento = eventos_auditados[-1]
    assert evento.descripcion == "TAR_SOBRE_DESCARGADO"
    assert evento.resultado == "Exitoso" and evento.accion == "SELECT"
    assert pin_generado(seg) not in str(eventos_auditados)


@pytest.mark.parametrize("aprobar", [False, True])
def test_fecha_pin_no_avanza_conserva_compensacion_original_del_sobre(
    client, conns, monkeypatch, seg, sobres, aprobar
):
    from app.core.security.pin_version import PinVersionNoDisponible

    _estado(monkeypatch, FILA) if aprobar else _pin(monkeypatch, seg)
    seg.custodiar()

    def no_avanza(*args, **kwargs):
        raise PinVersionNoDisponible()

    monkeypatch.setattr(repository, "guardar_pin_generado", no_avanza)
    respuesta = (
        client.post(f"{BASE}/301/estado", json={"estado": "Aprobada", "motivo": "lab"})
        if aprobar
        else client.post(f"{BASE}/301/pin")
    )
    assert respuesta.status_code == 503
    assert conns.seg.commits == conns.coop.commits == 0
    assert conns.seg.rollbacks >= 1
    assert not (sobres / "301.json").exists()


def test_commit_ambiguo_con_sobre_exige_reconciliar_sin_reintento(
    client, conns, monkeypatch, seg, sobres
):
    from unittest.mock import Mock

    _pin(monkeypatch, seg)
    guardar = Mock(wraps=repository.guardar_pin_generado)
    monkeypatch.setattr(repository, "guardar_pin_generado", guardar)
    conns.seg.falla_commit = DBAPIError("LAB", {}, Exception("resultado incierto"))
    respuesta = client.post(f"{BASE}/301/pin")
    assert respuesta.status_code == 503 and "reconcili" in respuesta.text
    guardar.assert_called_once()
    assert conns.seg.invalidated is True
    assert conns.coop.commits == 0
    # Conserva el descarte original de TAR-07; no implica que SQL haya revertido.
    assert not (sobres / "301.json").exists()


def test_baja_registra_historial_y_evento_de_cada_tarjeta_en_la_misma_conexion():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = [
        {"id_tarjeta": 301, "estado_anterior": "Generada", "id_agencia": "001"},
        {"id_tarjeta": 302, "estado_anterior": "Solicitada", "id_agencia": "002"},
    ]
    service.anular_por_baja_cliente(conn, 4, 12, 99, "192.0.2.10")

    actualizacion, historial_1, evento_1, historial_2, evento_2 = (
        llamada.args for llamada in conn.execute.call_args_list
    )
    assert actualizacion[1] == {"cliente": 4}
    for historial, evento, id_tarjeta, estado in (
        (historial_1, evento_1, 301, "Generada"),
        (historial_2, evento_2, 302, "Solicitada"),
    ):
        assert historial[1]["id_tarjeta"] == id_tarjeta
        assert historial[1]["estado_anterior"] == estado
        assert historial[1]["estado_actual"] == "Anulada"
        assert historial[1]["realizado_por"] == 12
        contenido = json.loads(evento[1]["contenido"])
        assert contenido["idObjetivo"] == str(id_tarjeta)
        assert contenido["idSolicitud"] == 99
        assert contenido["cambios"]["motivo"] == "BAJA_CLIENTE"
    conn.commit.assert_not_called()


@pytest.mark.parametrize("caso", ["publicada", "sin_publicar", "error"])
def test_conciliar_tarjeta_anulada_por_baja(monkeypatch, caso):
    cola = MagicMock()
    lectura = cola.cooperativa.connect.return_value.__enter__.return_value
    lectura.execute.side_effect = [
        SimpleNamespace(scalar=lambda: 100),
        SimpleNamespace(all=lambda: [(301, None, 1)]),
    ]
    conn = cola.cooperativa.begin.return_value.__enter__.return_value
    monkeypatch.setattr(
        aprobacion, "_cadena_solicitud", lambda *_a, **_k: {"Conciliada": False}
    )
    monkeypatch.setattr(
        aprobacion,
        "_solicitud_en_cola",
        lambda *_a: None if caso == "sin_publicar" else {"IdSolicitud": 90},
    )
    publicar = MagicMock()
    monkeypatch.setattr(aprobacion, "publicar", publicar)
    if caso == "error":
        cola.cancelar_sistema.side_effect = HTTPException(503)

    assert aprobacion.reconciliar(cola, "org_qa") == (
        (1, 0, 1) if caso == "error" else (1, 1, 0)
    )

    publicar.assert_not_called()
    if caso == "sin_publicar":
        cola.cancelar_sistema.assert_not_called()
    else:
        assert cola.cancelar_sistema.call_args.args[:3] == (
            90,
            "org_qa",
            "BAJA_CLIENTE",
        )
    assert conn.execute.call_count == (1 if caso == "error" else 2)
