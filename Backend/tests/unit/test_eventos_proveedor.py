"""NOT-L3.1 · Eventos de WorkOS: lectura, registro único y a quién se avisa."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Connection
from sqlalchemy.dialects import mssql
from sqlalchemy.exc import OperationalError

from app.core.database import entidad
from app.core.tareas import registro
from app.modules.auth import avisos_personal
from app.modules.auth import eventos_proveedor as proveedor


def _evento(tipo: str = "authentication.mfa_failed", **cambios: Any) -> dict[str, Any]:
    return {
        "id": "event_1",
        "event": tipo,
        "created_at": "2026-12-29T15:00:00.000Z",
        "data": {
            "user_id": "user_1",
            "email": "persona@example.com",
            "ip_address": "192.0.2.7",
        },
        "context": {"client_id": "client_1"},
    } | cambios


@pytest.fixture(autouse=True)
def ajustes(monkeypatch):
    monkeypatch.setattr(
        proveedor,
        "get_settings",
        lambda: SimpleNamespace(
            workos_client_id="client_1", workos_api_key=SecretStr("sk_prueba")
        ),
    )
    with entidad.en_entidad(entidad.Entidad(1)):
        yield


class Base:
    """Responde por tabla y guarda lo que se inserta."""

    def __init__(self, usuario: int | None = 7, guardado=False, reciente=False):
        self.usuario, self.guardado, self.reciente = usuario, guardado, reciente
        self.filas: list[dict[str, Any]] = []

    def execute(self, consulta):
        compilada = consulta.compile(dialect=mssql.dialect())
        sql, resultado = str(compilada), MagicMock()
        if sql.startswith("INSERT"):
            self.filas.append(compilada.params)
        elif "Usuarios" in sql:
            assert "COLLATE Latin1_General_100_BIN2" in sql
            resultado.scalar_one_or_none.return_value = self.usuario
        else:
            hay = self.reciente if "OrigenUTC" in sql else self.guardado
            resultado.first.return_value = ("event_0",) if hay else None
        return resultado


@pytest.fixture
def bitacora(monkeypatch):
    lista: list = []
    monkeypatch.setattr(
        proveedor.audit, "registrar_en_transaccion", lambda _c, e: lista.append(e)
    )
    return lista


def _registrar(base: Base, crudo: dict[str, Any]) -> bool:
    evento = proveedor.EventoWorkos.model_validate(crudo)
    return proveedor.registrar(cast(Connection, base), evento)


# REQ asvs 6.3.5
# REQ asvs 6.3.7
# REQ cruce K-REG-02
@pytest.mark.parametrize(
    ("evento", "tipo", "accion", "resultado"),
    [
        (
            "authentication_factor.verified",
            "FactorAgregado",
            "SEG_AUTENTICACION_CAMBIADA",
            "Exitoso",
        ),
        (
            "authentication_factor.deleted",
            "FactorRetirado",
            "SEG_AUTENTICACION_CAMBIADA",
            "Exitoso",
        ),
        (
            "password_reset.succeeded",
            "ClaveCambiada",
            "SEG_AUTENTICACION_CAMBIADA",
            "Exitoso",
        ),
        (
            "authentication.radar_risk_detected",
            "AccesoInusual",
            "SEG_ACCESO_INUSUAL",
            "Exitoso",
        ),
        ("authentication.mfa_failed", "SegundoFactor", "LOGIN", "Fallido"),
    ],
)
def test_cambio_o_acceso_inusual_deja_evento_y_aviso_pendiente(
    bitacora, evento, tipo, accion, resultado
):
    base = Base()
    assert _registrar(base, _evento(evento))
    (fila,) = base.filas
    assert (fila["Evento"], fila["UsuarioID"], fila["Tipo"]) == ("event_1", 7, tipo)
    assert fila["Avisado"] == 0 and fila["OrigenUTC"] == datetime(2026, 12, 29, 15)
    (registrado,) = bitacora
    assert (registrado.accion, registrado.resultado) == (accion, resultado)
    assert (registrado.usuario, registrado.ip) == (7, "192.0.2.7")
    # Sin datos personales en la descripción (K-REG-04)
    assert "persona@example.com" not in registrado.descripcion
    assert tipo in avisos_personal._MENSAJES


def test_un_fallo_suelto_queda_en_la_bitacora_sin_aviso(bitacora):
    base = Base()
    assert _registrar(base, _evento("authentication.password_failed"))
    assert base.filas[0]["Avisado"] == 1
    assert (bitacora[0].accion, bitacora[0].resultado) == ("LOGIN", "Fallido")


def test_el_segundo_factor_fallido_no_repite_el_aviso_en_15_minutos(bitacora):
    base = Base(reciente=True)
    assert _registrar(base, _evento())
    assert base.filas[0]["Avisado"] == 1 and len(bitacora) == 1


@pytest.mark.parametrize(
    ("base", "cambios"),
    [
        (Base(usuario=None), {}),
        (Base(guardado=True), {}),
        (Base(), {"context": {"client_id": "client_ajeno"}}),
        (Base(), {"data": {"user_id": None}}),
        (Base(), {"data": {"user_id": "user_1' OR 1=1"}}),
        (Base(), {"event": "user.created"}),
    ],
    ids=["otra entidad", "repetido", "otro cliente", "sin cuenta", "raro", "ajeno"],
)
def test_lo_que_no_corresponde_no_se_guarda(bitacora, base, cambios):
    assert not _registrar(base, _evento(**cambios))
    assert not base.filas and not bitacora


def test_una_ip_invalida_no_llega_a_la_bitacora(bitacora):
    datos = {"user_id": "user_1", "ip_address": "x\nfalso"}
    assert _registrar(Base(), _evento(data=datos))
    assert bitacora[0].ip is None


# --- Lectura -----------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch):
    """Respuestas en orden y las peticiones recibidas."""
    estado = SimpleNamespace(paginas=[], pedidos=[])

    def responder(pedido: httpx.Request) -> httpx.Response:
        estado.pedidos.append(pedido)
        codigo, cuerpo = estado.paginas.pop(0)
        return httpx.Response(codigo, content=json.dumps(cuerpo))

    cliente = httpx.Client
    monkeypatch.setattr(
        proveedor.httpx,
        "Client",
        lambda **kw: cliente(transport=httpx.MockTransport(responder), **kw),
    )
    return estado


def test_lee_todas_las_paginas(api):
    api.paginas = [
        (200, {"data": [{"id": "a"}], "list_metadata": {"after": "event_a"}}),
        (200, {"data": [{"id": "b"}], "list_metadata": {"after": None}}),
    ]
    leidos = list(proveedor.leer(datetime(2026, 12, 29, 14, 5, 6)))
    assert [e["id"] for e in leidos] == ["a", "b"]
    primera, segunda = (p.url.params for p in api.pedidos)
    # WorkOS solo acepta UTC con Z, y uno de los dos parámetros
    assert primera["range_start"] == "2026-12-29T14:05:06Z" and "after" not in primera
    assert segunda["after"] == "event_a" and "range_start" not in segunda
    assert primera.get_list("events") == list(proveedor.REGLAS)
    assert api.pedidos[0].headers["Authorization"] == "Bearer sk_prueba"
    assert "sk_prueba" not in str(api.pedidos[0].url)


def test_si_workos_falla_la_corrida_falla(api):
    api.paginas = [(503, {})]
    with pytest.raises(httpx.HTTPStatusError):
        list(proveedor.leer(datetime(2026, 12, 29)))


def test_desde_la_ultima_corrida_sin_errores():
    ahora = datetime(2026, 12, 29, 15)

    def desde(ultima):
        conn = MagicMock()
        conn.execute.return_value.scalar_one_or_none.return_value = ultima
        return proveedor._desde(conn, ahora)

    assert desde(None) == ahora - timedelta(hours=1)
    assert desde(ahora) == ahora - timedelta(minutes=10)
    assert desde(ahora - timedelta(days=60)) == ahora - timedelta(days=29)


# --- Tarea -------------------------------------------------------------------------


def test_un_evento_malo_no_detiene_a_los_demas(monkeypatch):
    caida = OperationalError("x", {}, Exception())
    guardar = Mock(side_effect=[caida, True, False])
    monkeypatch.setattr(proveedor, "get_engine", lambda _: MagicMock())
    monkeypatch.setattr(proveedor, "_desde", lambda *_: datetime(2026, 12, 29))
    monkeypatch.setattr(proveedor, "registrar", guardar)
    invalido = _evento(id="sin prefijo")
    monkeypatch.setattr(
        proveedor, "leer", lambda _d: iter([invalido, _evento(), _evento(), _evento()])
    )
    enviar = Mock(return_value=0)
    monkeypatch.setattr(avisos_personal, "enviar_pendientes", enviar)
    conteo = registro.TAREAS["SEG_EVENTOS_PROVEEDOR"].funcion()
    # El error deja la corrida parcial: la siguiente vuelve a leer desde el mismo punto
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (4, 1, 1)
    enviar.assert_called_once()


def test_la_migracion_deja_la_tarea_inactiva():
    from pathlib import Path

    (subida,) = (Path(__file__).resolve().parents[2] / "migrations/seguridad").glob(
        "*_seg_eventos_proveedor.up.sql"
    )
    sql = subida.read_text(encoding="utf-8")
    assert "'cada 60 s', 1, 15, 'I'" in sql
    assert "CREATE TABLE" not in sql and "ALTER TABLE" not in sql
    for regla in proveedor.REGLAS.values():
        assert regla.accion == "LOGIN" or f"'{regla.accion}'" in sql
