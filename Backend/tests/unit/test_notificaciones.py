"""NOT-I01 · Avisos por canales: decisión, despacho e historial. Base simulada en memoria;
el SQL se prueba en tests/integration/test_notificaciones_sql.py."""

import ast
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import HTTPException, Response
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.dialects import mssql

from app.core.api.errors import ProblemDetailsRoute
from app.core.api.rate_limit import contador
from app.core.config.logs import _AgregarTraceId
from app.core.database import entidad
from app.core.database.db import cooperativa
from app.core.security import modulos
from app.core.tareas import catalogo, registro
from app.core.trazabilidad import en_traza, trace_id
from app.main import app
from app.modules.auth import agencias
from app.modules.notificaciones import (
    canales,
    plantillas_repository,
    preferencias,
    repository,
    service,
)
from app.modules.notificaciones.canales import Mensaje, Respuesta, Simulador
from app.modules.notificaciones.modelos import Aviso, Intento, siguiente_paso
from app.modules.notificaciones.plantillas import Contenido
from app.modules.organizacion import repository as organizacion
from tests.sesion import simular_sesion, usuario_con_roles

# Lunes 2026-12-28, 10h00 en Ecuador
LUNES = datetime(2026, 12, 28, 15)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"


def _aviso(**cambios) -> Aviso:
    datos = {
        "clave": "RETIRO:1",
        "evento": "RETIRO",
        "categoria": "INFORMATIVO",
        "asunto": "Retiro realizado",
        "texto": "Se realizó un retiro de su cuenta.",
        "id_cliente": 11,
    }
    return Aviso(**(datos | cambios))


class Falsa:
    """Lo que hace el repositorio, sobre listas. `ahora` avanza solo al dormir."""

    def __init__(self) -> None:
        self.reloj = LUNES
        self.envios: dict[int, dict] = {}
        self.intentos_: list[dict] = []
        self.aplazamientos: list[tuple] = []
        self.abiertas = 0
        self.preferencia: list[str] = []
        self.parametros: dict[str, object] = {}
        self.cliente: dict | None = {
            "Estado": "Activo",
            "TelefonoCelular": "0991234567",
            "Email": "socio@example.com",
            "EmailVerificado": True,
        }
        self.persona = {
            "TipoCliente": "Natural",
            "Nombres": "Ana",
            "Apellidos": "Prueba",
            "RazonSocial": None,
        }
        # NOT-I02: versiones de plantilla, contenido compuesto y preferencias
        self.plantillas: list[dict] = []
        self.compuestos: dict[int, tuple] = {}
        self.trazas: dict[int, str] = {}
        self.preferencias_: dict[str, dict] = {}
        self.acciones: dict[str, str] = {}

    # Motor
    @contextmanager
    def begin(self):
        self.abiertas += 1
        try:
            yield self
        finally:
            self.abiertas -= 1

    connect = begin

    def dormir(self, segundos: float) -> None:
        assert self.abiertas == 0, "no se espera con una transacción abierta"
        self.reloj += timedelta(seconds=segundos)

    # Repositorio
    def previo(self, _conn, clave):
        for id_, e in self.envios.items():
            if e["aviso"].clave == clave:
                return id_, e["aviso"].huella
        return None

    def insertar(self, _conn, aviso, remitente, texto):
        id_ = len(self.envios) + 1
        self.envios[id_] = {
            "aviso": aviso,
            "Texto": texto,
            "Remitente": remitente,
            "Estado": "Pendiente",
            "Rondas": 0,
            "Proximo": self.reloj,
            "Token": None,
            "Motivo": None,
        }
        return id_

    def tomar(self, _conn, token, segundos, id_envio=None):
        for id_, e in sorted(self.envios.items(), key=lambda x: x[1]["Proximo"]):
            if id_envio not in (None, id_):
                continue
            vencido = e["Estado"] == "EnCurso" and e["Vence"] <= self.reloj
            if not vencido and (
                e["Estado"] != "Pendiente" or e["Proximo"] > self.reloj
            ):
                continue
            vence = self.reloj + timedelta(seconds=segundos)
            e.update(Estado="EnCurso", Token=token, Vence=vence)
            a = e["aviso"]
            return {
                "IdEnvio": id_,
                "Evento": a.evento,
                "Categoria": a.categoria,
                "IdCliente": a.id_cliente,
                "IdUsuario": a.id_usuario,
                "Remitente": e["Remitente"],
                "Asunto": a.asunto,
                "Texto": e["Texto"],
                "ViasMinimas": a.vias,
                "Rondas": e["Rondas"],
                "Ahora": self.reloj,
            }
        return None

    def milisegundos_para_el_proximo(self, _conn, id_envio=None):
        faltan = [
            (e["Proximo"] - self.reloj).total_seconds() * 1000
            for id_, e in self.envios.items()
            if e["Estado"] == "Pendiente" and id_envio in (None, id_)
        ]
        return max(int(min(faltan)), 0) if faltan else None

    def renovar(self, _conn, id_, token, _segundos):
        return self.envios[id_]["Token"] == token

    def soltar(self, _conn, id_, token, *, estado, motivo, proximo, nueva_ronda):
        e = self.envios[id_]
        if e["Token"] != token:
            return False
        e.update(Estado=estado, Motivo=motivo, Token=None)
        e["Proximo"] = proximo or e["Proximo"]
        e["Rondas"] += int(nueva_ronda)
        if estado == "Pendiente" and motivo and proximo:
            self.aplazamientos.append((id_, motivo, proximo))
        return True

    def ahora(self, _conn):
        return self.reloj

    def intentos(self, _conn, id_):
        return [
            Intento(i["canal"], i["resultado"], i["fin"])
            for i in self.intentos_
            if i["envio"] == id_
        ]

    def cerrar_huerfanos(self, _conn, id_):
        for i in self.intentos_:
            if i["envio"] == id_ and i["resultado"] == "EnCurso":
                i.update(resultado="Fallido", detalle="INTERRUMPIDO", fin=self.reloj)

    def abrir_intento(self, _conn, id_, canal, proveedor, destino):
        self.intentos_.append(
            {
                "envio": id_,
                "canal": canal,
                "destino": destino,
                "resultado": "EnCurso",
                "detalle": None,
                "inicio": self.reloj,
                "fin": None,
            }
        )
        return len(self.intentos_) - 1

    def cerrar_intento(self, _conn, id_, entregado, detalle):
        resultado = "Entregado" if entregado else "Fallido"
        self.intentos_[id_].update(resultado=resultado, detalle=detalle, fin=self.reloj)

    def orden(self, _conn, _cliente, _evento):
        return self.preferencia

    def cobranza_del_dia(self, _conn, id_, cliente, desde, hasta):
        return {
            i["canal"]
            for i in self.intentos_
            if i["envio"] != id_
            and self.envios[i["envio"]]["aviso"].categoria == "COBRANZA"
            and self.envios[i["envio"]]["aviso"].id_cliente == cliente
            and desde <= i["inicio"] < hasta
            and i["resultado"] == "Entregado"
        }

    def bloquear_cobranza(self, _conn, _cliente):
        return True

    def contacto_cliente(self, _conn, _id):
        return self.cliente

    def contacto_anterior(self, _conn, _id_envio):
        return None  # el aviso al contacto reemplazado: test_eventos_avisos.py

    def correo_usuario(self, _conn, _id):
        return "cajera@example.com"

    def utilizables(self, _conn, evento, segmento):
        filas = [
            f
            for f in self.plantillas
            if f["Evento"] == evento and f["Segmento"] in ("TODOS", segmento)
        ]
        vigentes = [f for f in filas if f["Estado"] == "Aprobada"]
        return vigentes, len(vigentes) < len(filas)

    def guardar_composicion(self, _conn, id_, monto, motivo, contenidos, traza):
        self.compuestos[id_] = (monto, motivo, dict(contenidos))
        self.trazas[id_] = traza

    def traza(self, _conn, id_):
        return self.trazas.get(id_)

    def leer_composicion(self, _conn, id_):
        return self.compuestos.get(id_, (None, None, {}))

    # Atajos de las pruebas
    def historia(self, id_=1):
        return [
            (i["canal"], i["resultado"]) for i in self.intentos_ if i["envio"] == id_
        ]

    def estado(self, id_=1):
        return self.envios[id_]["Estado"], self.envios[id_]["Motivo"]


@pytest.fixture
def base(monkeypatch):
    falsa = Falsa()
    ajustes = type("A", (), {"app_env": "development"})()
    monkeypatch.setattr(canales, "get_settings", lambda: ajustes)
    monkeypatch.setattr(service, "repository", falsa)
    monkeypatch.setattr(service, "get_engine", lambda _db: falsa)
    monkeypatch.setattr(
        service,
        "_parametro",
        lambda _c, clave, _f, omision: falsa.parametros.get(clave, omision),
    )
    monkeypatch.setattr(
        service.feriados, "es_habil", lambda _c, fecha: fecha.weekday() < 5
    )
    monkeypatch.setattr(
        organizacion,
        "obtener_entidad",
        lambda _c: {"razon_social": "Coop", "telefono": "022345678"},
    )
    for nombre in (
        "utilizables",
        "guardar_composicion",
        "leer_composicion",
        "traza",
    ):
        monkeypatch.setattr(plantillas_repository, nombre, getattr(falsa, nombre))
    monkeypatch.setattr(plantillas_repository, "persona", lambda _c, _id: falsa.persona)
    monkeypatch.setattr(plantillas_repository, "adjuntos", lambda _c, _ids: [])
    monkeypatch.setattr(
        preferencias.datos, "preferencias", lambda _c, _id: falsa.preferencias_
    )
    monkeypatch.setattr(
        preferencias.datos,
        "ultima_accion",
        lambda _c, _id, tipo: falsa.acciones.get(tipo),
    )
    return falsa


def _correr(base: Falsa, veces: int = 1):
    """`veces` ciclos de la tarea; entre uno y otro pasan 60 s."""
    conteo = service.Conteo()
    for n in range(veces):
        if n:
            base.reloj += timedelta(seconds=60)
        conteo = service._despachar(
            dormir=base.dormir, reloj=lambda: base.reloj.timestamp()
        )
    return conteo


# --- Aviso -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambios",
    [
        {"asunto": "Retiro\r\nBcc: otro@example.com"},
        {"asunto": " "},
        {"texto": "hola\x00"},
        {"texto": "a" * 2001},
        {"texto": "😀" * 1001},
        {"id_usuario": 7},
        {"id_cliente": None},
        {"categoria": "COBRANZA"},
        {"relacion": "DEUDOR"},
        {"clave": "con espacio"},
        {"evento": "retiro"},
    ],
)
def test_un_aviso_mal_formado_no_se_crea(cambios):
    with pytest.raises(ValueError):
        _aviso(**cambios)


def test_el_remitente_queda_en_una_linea(base, monkeypatch):
    nombre = "Coop\r\nBcc: otro@example.com\u2028 Uno"
    monkeypatch.setattr(
        organizacion, "obtener_entidad", lambda _c: {"razon_social": nombre}
    )
    service.encolar(base, _aviso())
    assert base.envios[1]["Remitente"] == "Coop Bcc: otro@example.com Uno"


def test_repetir_la_clave_no_crea_otro_envio(base):
    assert service.encolar(base, _aviso()) == service.encolar(base, _aviso()) == 1
    assert len(base.envios) == 1
    with pytest.raises(HTTPException) as error:
        service.encolar(base, _aviso(texto="Otro texto"))
    assert error.value.status_code == 409


# --- Canal alterno, reintentos y doble vía -----------------------------------------


def test_sms_apagado_agota_tres_reintentos_y_sale_por_correo_una_vez(base):
    base.parametros["NOT_SIMULADOR_SMS_DISPONIBLE"] = False
    service.encolar(base, _aviso())
    conteo = _correr(base)
    assert base.historia() == [("SMS", "Fallido")] * 4 + [("CORREO", "Entregado")]
    assert base.estado() == ("Entregado", None)
    assert (conteo.modificados, conteo.errores) == (1, 0)
    esperas = [
        (b["inicio"] - a["fin"]).total_seconds()
        for a, b in zip(base.intentos_[:3], base.intentos_[1:4], strict=True)
    ]
    assert esperas == [1, 2, 4]
    _correr(base, 3)
    assert len(base.intentos_) == 5


@pytest.mark.parametrize(
    ("categoria", "entregados"),
    [("INFORMATIVO", ["CORREO"]), ("SEGURIDAD", ["CORREO", "WHATSAPP"])],
)
def test_el_envio_inmediato_no_necesita_la_tarea(base, categoria, entregados):
    base.parametros["NOT_SIMULADOR_SMS_DISPONIBLE"] = False
    otro = service.encolar(base, _aviso(clave="otro"))
    propio = service.encolar(base, _aviso(categoria=categoria))
    service._despachar(propio, dormir=base.dormir, reloj=lambda: base.reloj.timestamp())
    historia = base.historia(propio)
    assert historia.count(("SMS", "Fallido")) == 4
    assert [c for c, r in historia if r == "Entregado"] == entregados
    assert base.estado(propio) == ("Entregado", None)
    assert base.estado(otro)[0] == "Pendiente"


def test_un_aviso_de_transaccion_llega_por_dos_vias_distintas(base):
    service.encolar(base, _aviso(categoria="OPERACION"))
    _correr(base)
    assert base.historia() == [("SMS", "Entregado"), ("CORREO", "Entregado")]
    assert base.estado()[0] == "Entregado"


def test_si_una_de_las_dos_vias_falla_la_reemplaza_la_alterna(base):
    base.parametros["NOT_SIMULADOR_SMS_DISPONIBLE"] = False
    service.encolar(base, _aviso(categoria="SEGURIDAD"))
    _correr(base)
    entregados = [c for c, r in base.historia() if r == "Entregado"]
    assert entregados == ["CORREO", "WHATSAPP"]
    assert base.estado()[0] == "Entregado"


def test_con_un_solo_contacto_el_aviso_de_seguridad_queda_parcial(base):
    base.cliente = None
    service.encolar(base, _aviso(categoria="SEGURIDAD"))
    _correr(base)
    assert base.estado() == ("Fallido", "SIN_CONTACTO")
    base.cliente = {"TelefonoCelular": None, "Email": None, "EmailVerificado": False}
    service.encolar(base, _aviso(clave="RETIRO:2", categoria="SEGURIDAD"))
    _correr(base)
    assert base.historia(2) == [("APP", "Entregado")]
    assert base.estado(2) == ("Parcial", "SIN_CANAL_ALTERNO")


def test_todos_los_canales_caidos_repite_por_rondas_y_termina(base):
    for canal in canales.CANALES:
        base.parametros[f"NOT_SIMULADOR_{canal}_DISPONIBLE"] = False
    base.parametros["NOT_REINTENTOS_POR_CANAL"] = 0
    service.encolar(base, _aviso())
    _correr(base)
    assert base.estado() == ("Pendiente", "CANALES_AGOTADOS")
    assert len(base.intentos_) == 4
    _correr(base, 45)
    assert base.estado() == ("Fallido", "CANALES_AGOTADOS")
    assert len(base.intentos_) == 12


def test_respeta_el_orden_de_la_persona(base):
    base.preferencia = ["WHATSAPP"]
    service.encolar(base, _aviso())
    _correr(base)
    assert base.historia() == [("WHATSAPP", "Entregado")]


def test_un_usuario_interno_recibe_por_correo(base):
    service.encolar(base, _aviso(id_cliente=None, id_usuario=7))
    _correr(base)
    assert base.historia() == [("CORREO", "Entregado")]


def test_un_conector_que_lanza_es_un_intento_fallido_sin_transaccion_abierta(
    base, monkeypatch, caplog
):
    claves = []

    def enviar(self, mensaje):
        assert base.abiertas == 0
        claves.append(mensaje.clave)
        if self.canal == "SMS":
            raise RuntimeError(f"no llega a {mensaje.destino}")
        return Respuesta(True)

    monkeypatch.setattr(Simulador, "enviar", enviar)
    service.encolar(base, _aviso())
    _correr(base)
    assert base.intentos_[0]["detalle"] == "ERROR_CONECTOR"
    assert base.estado()[0] == "Entregado"
    # Misma clave en cada reintento: el proveedor descarta el duplicado
    assert claves == ["1:SMS"] * 4 + ["1:CORREO"]
    assert "0991234567" not in caplog.text


def test_el_envio_y_sus_reintentos_llevan_la_traza_de_la_operacion(base, caplog):
    caplog.handler.addFilter(_AgregarTraceId())
    base.parametros["NOT_SIMULADOR_SMS_DISPONIBLE"] = False
    with en_traza("operacion-1"):
        service.encolar(base, _aviso())
    with en_traza("tarea-programada"):
        _correr(base)
        assert trace_id() == "tarea-programada"
    assert base.trazas == {1: "operacion-1"}
    fallos = [r for r in caplog.records if "NOT_INTENTO_FALLIDO" in r.getMessage()]
    assert [r.__dict__["trace_id"] for r in fallos] == ["operacion-1"] * 4
    assert "envio=1 canal=SMS motivo=CANAL_NO_DISPONIBLE" in fallos[0].getMessage()
    assert "0991234567" not in caplog.text


def test_los_logs_del_despacho_no_llevan_destino_ni_contenido(
    base, monkeypatch, caplog
):
    def enviar(self, mensaje):
        raise RuntimeError(f"{mensaje.destino} {mensaje.asunto} {mensaje.texto}")

    monkeypatch.setattr(Simulador, "enviar", enviar)
    caplog.set_level("DEBUG")
    service.encolar(base, _aviso(categoria="OPERACION"))
    _correr(base)
    registrado = "\n".join(
        f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records
    )
    assert "NOT_INTENTO_FALLIDO" in registrado and "ERROR_CONECTOR" in registrado
    aviso = _aviso()
    for dato in ("socio@example.com", "0991234567", aviso.asunto, aviso.texto):
        assert dato not in registrado


def test_un_aviso_anterior_sin_traza_abre_una_propia(base, caplog):
    caplog.handler.addFilter(_AgregarTraceId())
    base.parametros["NOT_SIMULADOR_SMS_DISPONIBLE"] = False
    service.encolar(base, _aviso())
    base.trazas.clear()
    _correr(base)
    fallos = [r for r in caplog.records if "NOT_INTENTO_FALLIDO" in r.getMessage()]
    assert fallos and all(r.__dict__["trace_id"] not in ("-", "") for r in fallos)


def test_un_proceso_que_muere_a_mitad_no_deja_el_aviso_perdido(base):
    service.encolar(base, _aviso())
    base.tomar(base, "muerto", 120)
    base.abrir_intento(base, 1, "SMS", "SIMULADOR_SMS", "***")
    _correr(base)
    assert base.historia() == [("SMS", "EnCurso")]
    base.reloj += timedelta(seconds=120)
    _correr(base)
    assert base.intentos_[0]["detalle"] == "INTERRUMPIDO"
    assert base.estado()[0] == "Entregado"


def test_un_error_en_un_aviso_no_detiene_los_demas(base, monkeypatch):
    service.encolar(base, _aviso())
    service.encolar(base, _aviso(clave="RETIRO:2"))
    original = base.contacto_cliente
    llamadas = []

    def contacto(conn, id_):
        llamadas.append(id_)
        if len(llamadas) == 1:
            raise HTTPException(503)
        return original(conn, id_)

    monkeypatch.setattr(base, "contacto_cliente", contacto)
    conteo = _correr(base)
    assert conteo.errores == 1 and base.estado(2)[0] == "Entregado"


def test_despachar_nunca_lanza(monkeypatch):
    def caido(_db):
        raise RuntimeError

    monkeypatch.setattr(service, "get_engine", caido)
    service.despachar(entidad.Entidad(1), 1)


def test_el_destino_solo_se_guarda_enmascarado(base):
    service.encolar(base, _aviso(categoria="OPERACION"))
    _correr(base)
    guardado = " ".join(i["destino"] for i in base.intentos_)
    assert "0991234567" not in guardado and "socio@" not in guardado


def test_un_socio_anonimizado_no_recibe_avisos(base):
    base.cliente = {
        "TelefonoCelular": "0000000000",
        "Email": "eliminado.11@anonimizado.invalid",
        "EmailVerificado": False,
    }
    service.encolar(base, _aviso())
    _correr(base)
    assert base.estado() == ("Fallido", "SIN_CONTACTO") and not base.intentos_


def test_en_produccion_el_simulador_no_da_nada_por_entregado(monkeypatch):
    ajustes = type("A", (), {"app_env": "production"})()
    monkeypatch.setattr(canales, "get_settings", lambda: ajustes)
    respuesta = Simulador("SMS", lambda: True).enviar(Mensaje("1", "", "", "", ""))
    assert respuesta == Respuesta(False, "SIN_PROVEEDOR")


# --- Cobranza y comercial ----------------------------------------------------------


def _cobranza(n: int, **cambios) -> Aviso:
    datos = {"clave": f"MORA:{n}", "categoria": "COBRANZA", "relacion": "DEUDOR"}
    return _aviso(**(datos | cambios))


@pytest.mark.parametrize(
    ("ahora", "apertura"),
    [
        # 06h59 del lunes -> 07h00; 20h00 del lunes -> martes; sábado -> lunes
        (datetime(2026, 12, 28, 11, 59), datetime(2026, 12, 28, 12)),
        (datetime(2026, 12, 29, 1), datetime(2026, 12, 29, 12)),
        (datetime(2027, 1, 2, 15), datetime(2027, 1, 4, 12)),
    ],
)
def test_la_cobranza_espera_al_horario_habil(base, ahora, apertura):
    base.reloj = ahora
    service.encolar(base, _cobranza(1))
    _correr(base)
    assert not base.intentos_
    assert base.estado() == ("Pendiente", "FUERA_DE_HORARIO")
    assert base.envios[1]["Proximo"] == apertura


def test_la_cobranza_aplazada_conserva_el_motivo_al_entregarse(base):
    base.reloj = datetime(2026, 12, 29, 2)  # lunes, 21h00 en Ecuador
    apertura = datetime(2026, 12, 29, 12)
    service.encolar(base, _cobranza(1))
    _correr(base)
    base.reloj = apertura
    _correr(base)
    assert base.estado() == ("Entregado", None)
    assert base.aplazamientos == [(1, "FUERA_DE_HORARIO", apertura)]


def test_sin_calendario_cargado_no_se_cobra(base, monkeypatch):
    monkeypatch.setattr(service.feriados, "es_habil", lambda *_: None)
    service.encolar(base, _cobranza(1))
    _correr(base)
    assert not base.intentos_ and base.estado()[1] == "FUERA_DE_HORARIO"


def test_la_cobranza_va_una_vez_al_dia_por_canal(base):
    for n in (1, 2, 3):
        service.encolar(base, _cobranza(n))
    _correr(base)
    # Correo validado y app; el celular no guarda validación del titular
    assert base.historia(1) == [("CORREO", "Entregado")]
    assert base.historia(2) == [("APP", "Entregado")]
    assert base.historia(3) == []
    assert base.estado(3) == ("Pendiente", "LIMITE_DIARIO_COBRANZA")
    assert base.envios[3]["Proximo"] == datetime(2026, 12, 29, 12)


def test_la_cobranza_no_usa_un_contacto_sin_validar(base):
    base.cliente["EmailVerificado"] = False
    service.encolar(base, _cobranza(1))
    _correr(base)
    assert base.historia() == [("APP", "Entregado")]


def test_un_aviso_comercial_no_sale_sin_autorizacion(base):
    service.encolar(base, _aviso(categoria="COMERCIAL"))
    _correr(base)
    assert base.estado() == ("Omitido", "SIN_AUTORIZACION") and not base.intentos_


def test_una_ronda_nueva_vuelve_a_probar_cada_canal():
    fallos = [Intento("SMS", "Fallido", LUNES)]
    paso = siguiente_paso(
        ["SMS"],
        fallos,
        vias=1,
        reintentos=0,
        rondas=1,
        ahora=LUNES + timedelta(minutes=5),
        con_contacto={"SMS"},
    )
    assert paso.canales == ("SMS",)


# --- Historial ---------------------------------------------------------------------

_FILA = {
    "IdEnvio": 1,
    "Evento": "RETIRO",
    "Categoria": "OPERACION",
    "Estado": "Entregado",
    "MotivoNoEnvio": None,
    "IdCliente": 11,
    "IdUsuario": None,
    "CreadoUtc": LUNES,
    "FinUtc": LUNES,
    "Cliente": "Ana Prueba",
}
URL = "/api/v1/notificaciones/envios"


@pytest.fixture
def cliente():
    simular_sesion(app)
    app.dependency_overrides[cooperativa] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_el_historial_filtra_por_dias_de_ecuador(cliente, monkeypatch):
    visto = {}

    def listar(_conn, filtros, salto, cantidad):
        visto.update(filtros, salto=salto, cantidad=cantidad)
        return [_FILA], 1

    monkeypatch.setattr(service.repository, "listar", listar)
    respuesta = cliente.get(
        URL,
        params={
            "desde": "2026-12-28",
            "hasta": "2026-12-28",
            "canal": "SMS",
            "estado": "Entregado",
            "evento": "RETIRO",
            "idCliente": 11,
            "page": 2,
        },
    )
    assert respuesta.status_code == 200
    assert respuesta.headers["cache-control"] == "no-store"
    assert respuesta.json()["items"][0]["creadoUtc"] == "2026-12-28T15:00:00Z"
    assert visto == {
        "desde": datetime(2026, 12, 28, 5),
        "hasta": datetime(2026, 12, 29, 5),
        "cliente": 11,
        "evento": "RETIRO",
        "canal": "SMS",
        "estado": "Entregado",
        "salto": 25,
        "cantidad": 25,
    }


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"desde": "2026-12-28", "hasta": "2026-12-27"},
        {"desde": "2025-01-01", "hasta": "2026-12-27"},
        {"desde": "2026-12-28", "hasta": "2026-12-28", "canal": "FAX"},
        {"desde": "2026-12-28", "hasta": "2026-12-28", "evento": "X' OR 1=1 --"},
    ],
)
def test_el_historial_rechaza_filtros_invalidos(cliente, params):
    assert cliente.get(URL, params=params).status_code in (400, 422)


def test_el_historial_admite_fechas_extremas(cliente, monkeypatch):
    monkeypatch.setattr(service.repository, "listar", lambda *_: ([], 0))

    def pedir(desde, hasta):
        return cliente.get(URL, params={"desde": desde, "hasta": hasta})

    tope = pedir("9999-12-01", "9999-12-31")
    assert (tope.status_code, tope.json()["code"]) == (422, "FECHA_FUERA_DE_RANGO")
    assert pedir("9999-12-01", "9999-12-30").status_code == 200
    assert pedir("0001-01-01", "0001-01-02").status_code == 200


# REQ asvs 15.3.7
@pytest.mark.parametrize("extra", [[("idEntidad", "2")], [("desde", "2026-01-01")]])
def test_el_historial_rechaza_parametros_repetidos_o_desconocidos(cliente, extra):
    params = [("desde", "2026-12-28"), ("hasta", "2026-12-28"), *extra]
    respuesta = cliente.get(URL, params=params)
    assert (respuesta.status_code, respuesta.json()["code"]) == (
        400,
        "PARAMETRO_INVALIDO",
    )
    # Lo que falta en la consulta no se toma de una cabecera ni del cuerpo
    otra_via = cliente.request(
        "GET",
        URL,
        params={"desde": "2026-12-28"},
        headers={"hasta": "2026-12-28"},
        json={"hasta": "2026-12-28"},
    )
    assert otra_via.status_code == 400
    simular_sesion(app, usuario_con_roles("CAJERO"))
    assert cliente.get(URL, params=params).status_code == 403


def _rutas_del_modulo() -> dict[str, Any]:
    rutas = {}
    for contexto in iter_route_contexts(app.routes):
        ruta: Any = getattr(contexto, "_effective_route", contexto)
        camino = str(contexto.path or ruta.path)
        if camino.startswith("/api/v1/notificaciones"):
            rutas[f"{sorted(contexto.methods or ())} {camino}"] = ruta
    assert len(rutas) > 20
    return rutas


# REQ asvs 15.3.3
def test_ninguna_escritura_del_modulo_admite_campos_de_mas():
    modelos = {
        nombre: ruta.body_field.field_info.annotation
        for nombre, ruta in _rutas_del_modulo().items()
        if ruta.body_field is not None
    }
    assert len(modelos) > 8
    for ruta, modelo in modelos.items():
        assert modelo.model_config.get("extra") == "forbid", ruta


# REQ asvs 14.3.2
def test_ninguna_respuesta_del_modulo_queda_en_cache():
    for nombre, ruta in _rutas_del_modulo().items():
        respuesta = Response()
        for dependencia in ruta.dependant.dependencies:
            if dependencia.call.__name__ == "_sin_cache":
                dependencia.call(respuesta)
        assert respuesta.headers.get("cache-control") == "no-store", nombre


def _contextos_del_alcance() -> list[Any]:
    """Notificaciones y la revisión de alertas de seguridad."""
    prefijos = (
        "/api/v1/notificaciones/",
        "/api/v1/auditoria/alertas",
        "/api/v1/auditoria/reglas-alerta",
    )
    contextos = [
        c
        for c in iter_route_contexts(app.routes)
        if str(c.path or "").startswith(prefijos)
    ]
    assert len(contextos) > 25
    return contextos


def test_todas_las_rutas_leen_el_json_con_el_mismo_lector(cliente, monkeypatch):
    for contexto in _contextos_del_alcance():
        ruta: Any = contexto
        assert isinstance(ruta.original_route, ProblemDetailsRoute), contexto.path

    guardados: list[Any] = []
    monkeypatch.setattr(preferencias, "guardar", lambda *a, **k: guardados.append(a))
    # Con otro lector, la clave repetida taparía la constante y el cuerpo pasaría
    for constante in ("NaN", "Infinity", "-Infinity"):
        cuerpo = f'{{"canales":["SMS"],"montoMinimo":{constante},"montoMinimo":100}}'
        respuesta = cliente.put(
            "/api/v1/notificaciones/clientes/11/preferencias",
            content=cuerpo,
            headers={"Content-Type": "application/json"},
        )
        assert (respuesta.status_code, respuesta.json()["code"]) == (
            400,
            "DATOS_INVALIDOS",
        )
    assert guardados == []


def test_un_metodo_no_declarado_se_rechaza(cliente):
    contextos = _contextos_del_alcance()
    patrones = [
        (re.compile(re.sub(r"\{\w+\}", "[^/]+", str(c.path))), c.methods or set())
        for c in contextos
    ]
    probadas = 0
    for camino in {re.sub(r"\{\w+\}", "1", str(c.path)) for c in contextos}:
        declarados = set().union(*(m for p, m in patrones if p.fullmatch(camino)))
        for metodo in (
            "GET",
            "HEAD",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "OPTIONS",
            "TRACE",
        ):
            if metodo not in declarados:
                contador.reiniciar()  # el máximo por IP no es lo que se prueba
                respuesta = cliente.request(metodo, camino)
                assert respuesta.status_code == 405, f"{metodo} {camino}"
                probadas += 1
    assert probadas > 100


def test_el_despacho_suelta_el_hilo_al_agotar_su_tiempo(base, monkeypatch):
    def enviar(self, _mensaje):
        base.reloj += timedelta(seconds=8)  # un conector lento
        return Respuesta(True)

    monkeypatch.setattr(Simulador, "enviar", enviar)
    for n in range(10):
        service.encolar(base, _aviso(clave=f"RETIRO:{n}"))
    conteo = _correr(base)
    # Con 20 s de presupuesto empiezan tres; los demás esperan al ciclo siguiente
    assert conteo.procesados == 3
    assert [e["Estado"] for e in base.envios.values()].count("Pendiente") == 7


def test_otra_agencia_no_ve_el_historial(cliente, monkeypatch):
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _id: False)
    for ruta in (f"{URL}?x=1", f"{URL}/1"):
        respuesta = cliente.get(ruta)
        assert (respuesta.status_code, respuesta.json()["code"]) == (
            403,
            "ACCESO_EXCLUSIVO_MATRIZ",
        )


def test_el_sql_del_modulo_es_fijo():
    """El SQL escrito a mano se arma solo con textos y constantes del propio código."""

    def fijo(nodo: ast.expr) -> bool:
        if isinstance(nodo, ast.BinOp):
            return fijo(nodo.left) and fijo(nodo.right)
        if isinstance(nodo, ast.Name):
            return nodo.id.isupper()
        return isinstance(nodo, ast.Constant)

    modulos_app = Path(service.__file__).parents[1]
    archivos = [
        *(modulos_app / "notificaciones").glob("*.py"),
        modulos_app / "auditoria" / "alertas.py",
    ]
    revisadas = 0
    for archivo in archivos:
        for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
            if not isinstance(nodo, ast.Call):
                continue
            nombre = getattr(nodo.func, "id", getattr(nodo.func, "attr", ""))
            assert nombre != "exec_driver_sql", archivo.name
            if nombre in ("text", "literal_column"):
                revisadas += 1
                assert fijo(nodo.args[0]), f"{archivo.name}:{nodo.lineno}"
    assert revisadas > 20


def test_un_filtro_viaja_como_parametro_de_la_consulta():
    """Lo que escriba quien consulta nunca forma parte del SQL."""
    ataque = "X'; DROP TABLE Notificaciones.Envio --"
    ejecutadas = []

    class Conn:
        def execute(self, sql, params=None):
            compilada = sql.compile(dialect=mssql.dialect())
            ejecutadas.append((str(compilada), {**compilada.params, **(params or {})}))
            return self

        def mappings(self):
            return []

        def scalar_one(self):
            return 0

    filtros = {
        "desde": LUNES,
        "hasta": LUNES,
        "cliente": 11,
        "evento": ataque,
        "canal": ataque,
        "estado": ataque,
    }
    repository.listar(cast(Connection, Conn()), filtros, 0, 25)
    assert ejecutadas
    for sql, params in ejecutadas:
        assert "DROP TABLE" not in sql
        assert ataque in params.values()


def test_el_detalle_muestra_intentos_y_deja_constancia(
    cliente, monkeypatch, eventos_auditados
):
    fila = _FILA | {
        "Remitente": "Coop",
        "Asunto": "Retiro",
        "Texto": "Se realizó un retiro.",
        "VersionPlantilla": None,
        "ViasMinimas": 2,
        "ProximoUtc": None,
    }
    intento = {
        "Canal": "SMS",
        "Proveedor": "SIMULADOR_SMS",
        "Numero": 1,
        "DestinoEnmascarado": "******4567",
        "Resultado": "Fallido",
        "Detalle": "CANAL_NO_DISPONIBLE",
        "InicioUtc": LUNES,
        "FinUtc": LUNES,
    }
    espera = {
        "Motivo": "FUERA_DE_HORARIO",
        "RegistradoUtc": LUNES,
        "HastaUtc": LUNES + timedelta(hours=1),
    }
    monkeypatch.setattr(
        service.repository,
        "detalle",
        lambda _c, i: (fila, [intento], [espera]) if i == 1 else None,
    )
    contenido = Contenido(9, "Retiro", "Retiro de 20,00 dólares.")
    monkeypatch.setattr(
        plantillas_repository,
        "leer_composicion",
        lambda _c, _i: (Decimal(20), "PLANTILLA_SIN_APROBAR", {"SMS": contenido}),
    )
    monkeypatch.setattr(plantillas_repository, "version", lambda _c, _i: {"Numero": 3})
    datos = cliente.get(f"{URL}/1").json()
    # Solo lo previsto: ni la clave, ni la huella, ni la versión interna de la plantilla
    assert set(datos) == {
        "idEnvio",
        "evento",
        "categoria",
        "estado",
        "motivoNoEnvio",
        "idCliente",
        "cliente",
        "idUsuario",
        "creadoUtc",
        "finUtc",
        "remitente",
        "asunto",
        "texto",
        "versionPlantilla",
        "viasMinimas",
        "proximoUtc",
        "monto",
        "motivoSinPlantilla",
        "contenidos",
        "intentos",
        "aplazamientos",
    }
    assert set(datos["intentos"][0]) == {
        "canal",
        "proveedor",
        "numero",
        "destino",
        "resultado",
        "detalle",
        "inicioUtc",
        "finUtc",
    }
    assert datos["intentos"][0]["detalle"] == "CANAL_NO_DISPONIBLE"
    assert datos["intentos"][0]["destino"] == "******4567"
    assert datos["aplazamientos"] == [
        {
            "motivo": "FUERA_DE_HORARIO",
            "registradoUtc": "2026-12-28T15:00:00Z",
            "hastaUtc": "2026-12-28T16:00:00Z",
        }
    ]
    assert datos["contenidos"] == [
        {
            "canal": "SMS",
            "asunto": "Retiro",
            "texto": "Retiro de 20,00 dólares.",
            "version": 3,
        }
    ]
    assert (datos["monto"], datos["motivoSinPlantilla"]) == (
        20,
        "PLANTILLA_SIN_APROBAR",
    )
    assert [e.accion for e in eventos_auditados] == ["NOT_ENVIO_CONSULTADO"]
    assert cliente.get(f"{URL}/2").status_code == 404


def test_un_cajero_no_ve_el_historial(cliente):
    simular_sesion(app, usuario_con_roles("CAJERO"))
    assert cliente.get(f"{URL}/1").status_code == 403


# --- Registro y migraciones --------------------------------------------------------


def test_la_tarea_y_el_modulo_estan_en_todas_las_entidades():
    assert modulos.POR_CODIGO["notificaciones"].base
    assert "NOT_DESPACHAR" in registro.TAREAS and "NOT_DESPACHAR" in registro.CADENCIAS
    assert catalogo.modulo_de("NOT_DESPACHAR") is None


def test_la_tarea_nace_inactiva():
    sql = (
        MIGRACIONES / "seguridad/202612281202_notificaciones_tarea.up.sql"
    ).read_text(encoding="utf-8")
    assert "v.VentanaEsperadaMin, 'I'" in sql


def test_las_migraciones_aislan_por_entidad_y_protegen_la_evidencia():
    alta = (
        MIGRACIONES / "cooperativa/202612281200_notificaciones_envios.up.sql"
    ).read_text(encoding="utf-8")
    for tabla in ("Envio", "Intento", "Aplazamiento", "OrdenCanal"):
        assert f"fn_Filtro(IdEntidad) ON Notificaciones.{tabla}" in alta
        assert f"fn_Bloqueo(IdEntidad) ON Notificaciones.{tabla}" in alta
        assert f"@level1name=N'{tabla}'" in alta
    assert "UNIQUE (IdEntidad, ClaveIdempotencia)" in alta
    assert alta.count("AFTER UPDATE, DELETE") == 3
    assert "GRANT DELETE" not in alta
    for ruta in MIGRACIONES.glob("*/2026122812*_notificaciones_*.sql"):
        sql = ruta.read_text(encoding="utf-8")
        assert sql.startswith("-- multientidad: una-vez\n")
        assert sql.index("migration_database") < sql.index("BEGIN TRANSACTION")
