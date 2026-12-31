"""NOT-I02 · Plantillas aprobadas, preferencias y altas o bajas. Base simulada en memoria;
el SQL se prueba en tests/integration/test_notificaciones_plantillas_sql.py."""

import json
import logging
import time as reloj_real
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.documentos import ArchivoRechazado, ServicioDocumentos, analisis
from app.core.documentos.almacen import AlmacenMemoria
from app.core.documentos.clamav import AnalisisNoDisponible
from app.core.pdf import DocumentoPdf
from app.main import app
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.notificaciones import adjuntos as carga
from app.modules.notificaciones import (
    alertas_router,
    plantillas_repository,
    plantillas_router,
    plantillas_service,
    preferencias,
    preferencias_router,
    ritmo,
    service,
)
from app.modules.notificaciones import router as avisos_router
from app.modules.notificaciones.canales import Respuesta, Simulador
from app.modules.notificaciones.modelos import DESFASE, Aviso, ocultar_tarjetas
from app.modules.notificaciones.plantillas import (
    EVENTOS,
    MAX_SMS,
    OBLIGATORIAS,
    PROTECCION,
    dinero,
    ejemplo,
    reemplazar,
    revisar,
    texto_del_sistema,
)
from tests.sesion import ID_AUDITORIA, simular_sesion, usuario_con_roles
from tests.unit.test_notificaciones import (  # noqa: F401
    LUNES,
    Falsa,
    _correr,
    base,
)

MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
CONN = cast(Connection, None)
CUOTA = "{{nombre}}, su cuota de {{monto}} vence el {{fecha_vencimiento}}. {{baja}}"
SIN_FRASE = (
    "Se debitó {{monto}} de su cuenta {{cuenta}} el {{fecha}}, comprobante "
    "{{referencia}}. Si no lo reconoce, {{canal_reporte}}."
)
RETIRO = "Transacción exitosa. " + SIN_FRASE
SEGURO = "{{canal_reporte}} {{proteccion}}"


def _codigo(error: Any) -> str:
    return cast(dict[str, Any], error.value.detail)["code"]


def _version(evento: str, cuerpo: str, **cambios: Any) -> dict[str, Any]:
    return {
        "Evento": evento,
        "Canal": "SMS",
        "Segmento": "TODOS",
        "Estado": "Aprobada",
        "IdVersion": 1,
        "Asunto": "Aviso",
        "Cuerpo": cuerpo,
    } | cambios


def _cuota(monto: str = "20", **cambios: Any) -> Aviso:
    datos: dict[str, Any] = {
        "clave": f"CUOTA:{monto}",
        "evento": "CUOTA_POR_VENCER",
        "categoria": "INFORMATIVO",
        "asunto": "Su cuota está por vencer",
        "texto": "Tiene una cuota por vencer.",
        "id_cliente": 11,
        "monto": Decimal(monto),
        "datos": {"fecha_vencimiento": "05/01/2027", "numero_cuota": "3"},
    }
    return Aviso(**(datos | cambios))


def _pref(**cambios: Any) -> dict[str, dict[str, Any]]:
    fila = {"Activo": True, "HoraDesde": None, "HoraHasta": None, "MontoMinimo": None}
    return {c: fila | cambios for c in ("APP", "SMS", "CORREO", "WHATSAPP")}


# --- Criterio de aceptación --------------------------------------------------------


@pytest.mark.parametrize(
    ("monto", "estado"),
    [
        ("20", ("Omitido", "MONTO_MENOR_AL_MINIMO")),
        ("100", ("Entregado", None)),
        ("150", ("Entregado", None)),
    ],
)
def test_minimo_de_100_filtra_el_recordatorio(base: Falsa, monto, estado):  # noqa: F811
    base.preferencias_ = _pref(MontoMinimo=Decimal(100))
    service.encolar(cast(Connection, base), _cuota(monto))
    _correr(base)
    assert base.estado() == estado


@pytest.mark.parametrize(
    ("evento", "categoria"),
    [("MOVIMIENTO_DEBITO", "OPERACION"), ("PIN_CAMBIADO", "SEGURIDAD")],
)
def test_un_retiro_y_un_cambio_de_clave_salen_siempre(base, evento, categoria):  # noqa: F811
    """K-CNS-36: ni el mínimo, ni los canales, ni el horario, ni la baja los detienen."""
    base.preferencias_ = _pref(
        Activo=False, MontoMinimo=Decimal(100), HoraDesde=time(1), HoraHasta=time(2)
    )
    base.acciones = {"INFORMATIVO": "BAJA", "COMERCIAL": "OPOSICION"}
    service.encolar(base, _cuota(evento=evento, categoria=categoria))
    _correr(base)
    assert base.historia() == [("SMS", "Entregado"), ("CORREO", "Entregado")]


def test_un_evento_obligatorio_mal_clasificado_tampoco_se_filtra(base):  # noqa: F811
    base.acciones = {"INFORMATIVO": "BAJA"}
    service.encolar(base, _cuota(evento="MOVIMIENTO_DEBITO"))
    _correr(base)
    assert base.estado()[0] == "Entregado"
    assert base.compuestos[1][1] == "PLANTILLA_DE_OTRA_CATEGORIA"


@pytest.fixture
def enviados(monkeypatch):
    mensajes = {}

    def enviar(self, mensaje):
        mensajes[self.canal] = mensaje
        return Respuesta(True)

    monkeypatch.setattr(Simulador, "enviar", enviar)
    return mensajes


def test_la_plantilla_aprobada_reemplaza_nombre_y_monto(base, enviados):  # noqa: F811
    base.plantillas = [_version("CUOTA_POR_VENCER", CUOTA)]
    service.encolar(base, _cuota("1234.5"))
    # Lo que cambie después no altera un aviso ya guardado
    base.plantillas[0]["Cuerpo"] = "Otro texto"
    _correr(base)
    assert enviados["SMS"].texto == (
        "Ana Prueba, su cuota de 1.234,50 dólares vence el 05/01/2027. Para dejar de "
        "recibir estos avisos, comuníquese con Coop al teléfono 022345678."
    )


@pytest.mark.parametrize("estado", ["Borrador", "EnAprobacion"])
def test_una_plantilla_sin_aprobar_no_se_usa_y_queda_el_motivo(
    base,  # noqa: F811
    enviados,
    estado,
):
    base.plantillas = [_version("MOVIMIENTO_DEBITO", RETIRO, Estado=estado)]
    aviso = _cuota(evento="MOVIMIENTO_DEBITO", categoria="OPERACION")
    service.encolar(base, aviso)
    _correr(base)
    # El aviso obligatorio sale igual, con el texto del sistema
    assert enviados["SMS"].texto == aviso.texto
    assert base.compuestos[1][1:] == ("PLANTILLA_SIN_APROBAR", {})


def test_si_falta_un_dato_sale_el_texto_del_sistema(base, enviados):  # noqa: F811
    base.plantillas = [_version("CUOTA_POR_VENCER", CUOTA)]
    service.encolar(base, _cuota(datos={}))
    _correr(base)
    assert enviados["SMS"].texto == "Tiene una cuota por vencer."
    assert base.compuestos[1][1] == "DATOS_INCOMPLETOS"


def _version_sms_larga(evento: str, extra: int) -> dict[str, Any]:
    """Con «Ana Prueba» (10 caracteres), el resultado mide MAX_SMS + extra."""
    return _version(evento, "{{nombre}}" + "a" * (MAX_SMS - 10 + extra))


def test_un_sms_que_pasa_del_maximo_sale_con_el_texto_del_sistema(base, enviados):  # noqa: F811
    base.plantillas = [
        _version_sms_larga("MOVIMIENTO_DEBITO", 1),
        # Al correo sí le cabe el mismo texto
        _version_sms_larga("MOVIMIENTO_DEBITO", 1) | {"Canal": "CORREO"},
    ]
    aviso = _cuota(evento="MOVIMIENTO_DEBITO", categoria="OPERACION")
    service.encolar(base, aviso)
    _correr(base)
    assert base.estado() == ("Entregado", None)
    assert enviados["SMS"].texto == aviso.texto
    assert len(enviados["CORREO"].texto) == MAX_SMS + 1
    assert base.compuestos[1][1] == "SMS_DEMASIADO_LARGO"


def test_un_sms_en_el_maximo_usa_la_plantilla(base, enviados):  # noqa: F811
    base.plantillas = [_version_sms_larga("MOVIMIENTO_DEBITO", 0)]
    service.encolar(base, _cuota(evento="MOVIMIENTO_DEBITO", categoria="OPERACION"))
    _correr(base)
    assert len(enviados["SMS"].texto) == MAX_SMS
    assert base.compuestos[1][1] == "SIN_PLANTILLA"  # de los demás canales


def test_una_promocion_demasiado_larga_no_sale_por_sms(base, enviados):  # noqa: F811
    base.acciones = {"COMERCIAL": "CONFIRMACION"}
    base.plantillas = [_version_sms_larga("CAMPANA_COMERCIAL", 1)]
    service.encolar(base, _cuota(evento="CAMPANA_COMERCIAL", categoria="COMERCIAL"))
    _correr(base)
    assert enviados == {}
    assert base.compuestos[1][1] == "SMS_DEMASIADO_LARGO"


def test_la_plantilla_del_segmento_gana_a_la_general(base):  # noqa: F811
    base.persona = base.persona | {"TipoCliente": "Juridico", "RazonSocial": "Uno SA"}
    base.plantillas = [
        _version("CUOTA_POR_VENCER", "{{nombre}} {{baja}}", Segmento="JURIDICO"),
        _version("CUOTA_POR_VENCER", CUOTA, IdVersion=2),
    ]
    service.encolar(base, _cuota())
    contenido = base.compuestos[1][2]["SMS"]
    assert contenido.id_version == 1 and contenido.texto.startswith("Uno SA ")


# --- Comercial, canales y horario --------------------------------------------------


@pytest.mark.parametrize(
    ("accion", "plantilla", "estado"),
    [
        (None, True, ("Omitido", "SIN_AUTORIZACION")),
        ("ALTA", True, ("Omitido", "SIN_CONFIRMACION")),
        ("BAJA", True, ("Omitido", "BAJA_DEL_CLIENTE")),
        ("OPOSICION", True, ("Omitido", "BAJA_DEL_CLIENTE")),
        ("CONFIRMACION", False, ("Omitido", "SIN_PLANTILLA_APROBADA")),
        ("CONFIRMACION", True, ("Entregado", None)),
    ],
)
def test_lo_comercial_exige_autorizacion_confirmada_y_plantilla(
    base,  # noqa: F811
    accion,
    plantilla,
    estado,
):
    base.acciones = {"COMERCIAL": accion}
    if plantilla:
        base.plantillas = [_version("CAMPANA_COMERCIAL", "Conozca más. {{baja}}")]
    service.encolar(base, _cuota(evento="CAMPANA_COMERCIAL", categoria="COMERCIAL"))
    _correr(base)
    assert base.estado() == estado


def test_una_baja_entre_reintentos_detiene_el_envio(base, monkeypatch):  # noqa: F811
    def enviar(self, _mensaje):
        base.acciones = {"INFORMATIVO": "BAJA"}
        return Respuesta(False, "CANAL_NO_DISPONIBLE")

    monkeypatch.setattr(Simulador, "enviar", enviar)
    service.encolar(base, _cuota())
    _correr(base)
    assert base.historia() == [("SMS", "Fallido")]
    assert base.estado() == ("Omitido", "BAJA_DEL_CLIENTE")


def test_una_baja_justo_despues_de_entregar_no_cambia_el_resultado(
    base,  # noqa: F811
    monkeypatch,
):
    def enviar(self, _mensaje):
        base.acciones = {"INFORMATIVO": "BAJA"}
        return Respuesta(True)

    monkeypatch.setattr(Simulador, "enviar", enviar)
    service.encolar(base, _cuota())
    _correr(base)
    assert base.estado() == ("Entregado", None)


def test_solo_usa_los_canales_activos(base):  # noqa: F811
    base.preferencias_ = _pref(Activo=False)
    base.preferencias_["CORREO"]["Activo"] = True
    service.encolar(base, _cuota())
    _correr(base)
    assert base.historia() == [("CORREO", "Entregado")]


def test_fuera_del_horario_preferido_espera_a_que_abra(base):  # noqa: F811
    # Son las 10h00 en Ecuador
    base.preferencias_ = _pref(HoraDesde=time(14), HoraHasta=time(18))
    service.encolar(base, _cuota())
    _correr(base)
    assert base.estado() == ("Pendiente", "FUERA_DE_HORARIO_PREFERIDO")
    base.reloj = datetime(2026, 12, 28, 19)
    assert base.envios[1]["Proximo"] == base.reloj
    _correr(base)
    assert base.estado() == ("Entregado", None)


@pytest.mark.parametrize(
    ("hora_utc", "sale"), [(4, True), (10, True), (11, False), (2, False)]
)
def test_un_horario_puede_cruzar_la_medianoche(hora_utc, sale):
    # De 22h00 a 06h00 en Ecuador es de 03h00 a 11h00 UTC
    filtro = preferencias.filtrar(
        "INFORMATIVO",
        None,
        None,
        cast(Any, _pref(HoraDesde=time(22), HoraHasta=time(6))),
        datetime(2026, 12, 28, hora_utc),
    )
    assert (filtro.motivo is None) == sale


@pytest.mark.parametrize(
    ("dia", "hora", "horario", "espera"),
    [
        # Diciembre de 2026, hora de Ecuador: el 28 es lunes; el 25, viernes
        (28, 8, None, None),
        (28, 19, None, None),
        (28, 7, None, (28, 8)),
        (28, 20, None, (29, 8)),
        (25, 20, None, (28, 8)),
        (26, 10, None, (28, 8)),
        (27, 10, None, (28, 8)),
        # Pidió otras horas: rigen las suyas, y tampoco en fin de semana
        (28, 21, (time(18), time(22)), None),
        (28, 10, (time(18), time(22)), (28, 18)),
        (26, 19, (time(18), time(22)), (28, 18)),
    ],
)
def test_lo_comercial_sale_de_lunes_a_viernes_de_8_a_20(dia, hora, horario, espera):
    """K-CNS-18."""
    filas = _pref(HoraDesde=horario[0], HoraHasta=horario[1]) if horario else {}
    ahora = datetime(2026, 12, dia, hora) + DESFASE
    filtro = preferencias.filtrar(
        "COMERCIAL", None, "CONFIRMACION", cast(Any, filas), ahora
    )
    if espera is None:
        assert filtro.motivo is None
    else:
        assert filtro.motivo == "FUERA_DE_HORARIO_COMERCIAL"
        assert filtro.proximo == datetime(2026, 12, *espera) + DESFASE
    # Un recordatorio sin horario pedido no espera
    if not horario:
        otro = preferencias.filtrar("INFORMATIVO", None, None, {}, ahora)
        assert otro.motivo is None


def test_una_promocion_del_sabado_espera_al_lunes(base):  # noqa: F811
    base.acciones = {"COMERCIAL": "CONFIRMACION"}
    base.plantillas = [_version("CAMPANA_COMERCIAL", "Conozca más. {{baja}}")]
    base.reloj = datetime(2026, 12, 26, 15)
    service.encolar(base, _cuota(evento="CAMPANA_COMERCIAL", categoria="COMERCIAL"))
    _correr(base)
    assert base.estado() == ("Pendiente", "FUERA_DE_HORARIO_COMERCIAL")
    assert base.envios[1]["Proximo"] == datetime(2026, 12, 28, 13)
    base.reloj = datetime(2026, 12, 28, 13)
    _correr(base)
    assert base.estado() == ("Entregado", None)


def test_un_aviso_de_seguridad_recuerda_que_no_se_piden_claves(base, enviados):  # noqa: F811
    """K-SEG-162, también sin plantilla y sin cambiar la huella."""
    aviso = _cuota(evento="PIN_CAMBIADO", categoria="SEGURIDAD", texto="Cambió su PIN.")
    id_envio = service.encolar(base, aviso)
    assert service.encolar(base, aviso) == id_envio
    _correr(base)
    assert enviados["SMS"].texto == f"Cambió su PIN. {PROTECCION}"
    largo = _cuota(evento="PIN_CAMBIADO", categoria="SEGURIDAD", texto="a" * 2000)
    assert texto_del_sistema(largo) == largo.texto
    assert texto_del_sistema(_cuota()) == _cuota().texto


def test_sin_ningun_canal_no_se_envia():
    filtro = preferencias.filtrar(
        "INFORMATIVO", None, None, cast(Any, _pref(Activo=False)), LUNES
    )
    assert filtro.motivo == "CANALES_DESACTIVADOS"


# --- Reglas del texto --------------------------------------------------------------


@pytest.mark.parametrize(
    ("evento", "cuerpo", "parte"),
    [
        ("PIN_CAMBIADO", "{{saldo}} {{canal_reporte}} {{proteccion}}", "variables"),
        ("PIN_CAMBIADO", "{{canal_reporte}} {{proteccion}} {{ 7*7 }}", "variables"),
        ("PIN_CAMBIADO", "{{canal_reporte}} {{proteccion}} {% x %}", "variables"),
        (
            "PIN_CAMBIADO",
            "Entre a coop.fin.ec {{canal_reporte}} {{proteccion}}",
            "enlaces",
        ),
        ("PIN_CAMBIADO", "Vea https://x {{canal_reporte}} {{proteccion}}", "enlaces"),
        (
            "PIN_CAMBIADO",
            "4111 1111 1111 1111 {{canal_reporte}} {{proteccion}}",
            "tarjeta",
        ),
        (
            "PIN_CAMBIADO",
            "Envíenos su contraseña. {{canal_reporte}} {{proteccion}}",
            "claves",
        ),
        (
            "PIN_CAMBIADO",
            "Confirme el código recibido. {{canal_reporte}} {{proteccion}}",
            "claves",
        ),
        ("PIN_CAMBIADO", "Se cambió su clave. {{proteccion}}", "canal_reporte"),
        ("PIN_CAMBIADO", "Se cambió su clave. {{canal_reporte}}", "proteccion"),
        ("CUOTA_POR_VENCER", "Su cuota vence.", "baja"),
        ("MOVIMIENTO_DEBITO", "Débito de $20. " + RETIRO, "completas"),
        ("MOVIMIENTO_DEBITO", "Débito por ATM. " + RETIRO, "completas"),
        ("MOVIMIENTO_DEBITO", "Débito cta. ahorros. " + RETIRO, "completas"),
        # K-CAN-27, K-CAN-20
        ("MOVIMIENTO_DEBITO", RETIRO.replace("{{monto}}", ""), "{{monto}}"),
        ("MOVIMIENTO_CREDITO", RETIRO.replace("{{fecha}}", ""), "{{fecha}}"),
        ("MOVIMIENTO_REVERSO", RETIRO.replace("{{referencia}}", ""), "{{referencia}}"),
        ("OPERACION_RECHAZADA", SIN_FRASE.replace("{{cuenta}}", ""), "{{cuenta}}"),
        ("MOVIMIENTO_DEBITO", SIN_FRASE, "transacción exitosa"),
        ("MOVIMIENTO_CREDITO", SIN_FRASE, "transacción exitosa"),
        ("MOVIMIENTO_REVERSO", SIN_FRASE, "transacción exitosa"),
        ("CUOTA_VENCIDA", "Avisaremos a su empleador. {{canal_reporte}}", "amenazar"),
        ("PIN_CAMBIADO", "a" * 451 + SEGURO, "SMS"),
    ],
)
def test_no_se_guarda_un_texto_que_incumple(evento, cuerpo, parte):
    faltas = revisar(EVENTOS[evento], "SMS", "Aviso", cuerpo)
    assert len(faltas) == 1 and parte in faltas[0]


@pytest.mark.parametrize(
    ("evento", "cuerpo"),
    [
        ("MOVIMIENTO_DEBITO", RETIRO),
        ("MOVIMIENTO_CREDITO", "Transaccion  Exitosa. " + SIN_FRASE),
        ("MOVIMIENTO_REVERSO", "{{detalle}} " + SIN_FRASE),
        ("OPERACION_RECHAZADA", SIN_FRASE.replace("{{referencia}}", "")),
        (
            "PIN_CAMBIADO",
            "No comparta su clave con nadie. {{canal_reporte}} {{proteccion}}",
        ),
        (
            "PIN_CAMBIADO",
            "Nunca le pediremos su contraseña. {{canal_reporte}} {{proteccion}}",
        ),
        (
            "PIN_CAMBIADO",
            "Se cambió la clave de su tarjeta. {{canal_reporte}} {{proteccion}}",
        ),
        ("CUOTA_VENCIDA", "Podemos iniciar acciones legales. {{canal_reporte}}"),
        ("CUOTA_POR_VENCER", CUOTA),
        ("DOCUMENTO_VENCIDO", "Escriba a ayuda@example.com. {{baja}}"),
    ],
)
def test_un_texto_correcto_se_acepta(evento, cuerpo):
    assert revisar(EVENTOS[evento], "SMS", "Aviso", cuerpo) == []


def test_la_frase_va_en_el_cuerpo_y_no_solo_en_el_asunto():
    faltas = revisar(
        EVENTOS["MOVIMIENTO_DEBITO"], "CORREO", "Transacción exitosa", SIN_FRASE
    )
    assert faltas == ["Incluya la frase «transacción exitosa» o {{detalle}}."]


def _faltas(texto: str) -> list[str]:
    evento = EVENTOS["DOCUMENTO_VENCIDO"]
    return revisar(evento, "CORREO", "Aviso", f"{texto} {{{{baja}}}}")


@pytest.mark.parametrize(
    ("texto", "parte"),
    [
        ("Entre a premios.shop", "enlaces"),
        ("Entre a Premios.Shop", "enlaces"),
        ("Entre a Premios.Xyz/ganar", "enlaces"),
        ("Entre a premios.com.Gracias por su visita", "enlaces"),
        ("Entre a premios.com-promo", "enlaces"),
        ("Entre a premios.com.28", "enlaces"),
        ("Entre a bit.ly.pdf", "enlaces"),
        ("Entre a premios\uff0eshop", "enlaces"),
        ("Entre a {{institucion}}.shop", "enlaces"),
        ("Pague su cuota.Gracias", "espacio después del punto"),
        ("Entre a COOP.XYZ", "enlaces"),
        ("Entre a Coop.Com", "enlaces"),
        ("Entre a {{institucion}}.com", "enlaces"),
        ("Entre a ftp://archivos", "enlaces"),
        ("Entre a banco.xn--p1ai", "enlaces"),
        ("Escriba a ayuda@example.com o entre a coop.fin.ec", "enlaces"),
        ("Deme su clave", "claves"),
        ("Denos su clave", "claves"),
        ("Dinos tu pin", "claves"),
        ("Pásenos su clave", "claves"),
        ("Cuéntenos su PIN", "claves"),
        ("Solicitamos su clave", "claves"),
        ("Dé su clave al asesor", "claves"),
        ("Dicte la clave", "claves"),
        ("Necesitamos su clave", "claves"),
        ("Necesitamos que nos dicte su clave", "claves"),
        ("Su cla\u200bve", "invisibles"),
        ("Su cla\u00adve", "invisibles"),
        ("Texto \u202eal revés", "invisibles"),
        ("Una\u200dletra", "invisibles"),
        ("\U0001f469\u200d", "invisibles"),
    ],
)
def test_detecta_enlaces_peticiones_de_claves_e_invisibles(texto, parte):
    faltas = _faltas(texto)
    assert len(faltas) == 1 and parte in faltas[0]


@pytest.mark.parametrize(
    "texto",
    [
        "Escriba a juan.perez@example.com.",
        "Escriba a juan.perez+avisos@example.com",
        "Uno S.A. y Dos C.A. atienden desde las 8 a.m. en EE.UU.",
        "Vence el 28.12.2026 a las 10.30 por 1.234,50 dólares",
        "Traiga un documento, p.ej. la cédula, a la cta.cte. de siempre",
        "Se registró un cambio de su clave el mes pasado",
        "Nunca dé su clave",
        "\U0001f642\u200d\u2194\ufe0f",
        "Revise tarifas.pdf y espere...pronto llamaremos",
        "Nunca nos dicte su clave",
        "No le dé ni le dicte a nadie su clave",
        "Jamás necesitamos su clave",
        "Necesitamos que no comparta su clave",
        "Nunca comparta, entregue o escriba su clave",
        "Listo \U0001f469\u200d\U0001f4bb \u2764\ufe0f\u200d\U0001f525",
        "\U0001f469\U0001f3fd\u200d\u2695\ufe0f",
    ],
)
def test_no_marca_correos_abreviaturas_ni_negaciones(texto):
    assert _faltas(texto) == []


@pytest.mark.parametrize(
    "trozo",
    ["a", "a.", "a@", "a+", "-.", "dime ", "no nos ", "ingrese ", "{{ ", " ", "4 "],
)
def test_revisar_no_se_atasca_con_una_entrada_hostil(trozo):
    hostil = (trozo * 2000)[:2000]
    inicio = reloj_real.perf_counter()
    for evento in EVENTOS.values():
        revisar(evento, "CORREO", hostil[:150], hostil)
    # Trece eventos: lo normal son décimas; con retroceso exponencial no terminaría
    assert reloj_real.perf_counter() - inicio < 5


def test_un_valor_con_llaves_no_se_vuelve_a_interpretar():
    """ASVS 1.3.7: sin inyección de plantillas."""
    datos = {"nombre": "{{monto}} {{7*7}}", "monto": "20"}
    assert reemplazar("{{nombre}} {{ monto }}", datos) == "{{monto}} {{7*7}} 20"


def test_ningun_aviso_lleva_un_numero_de_tarjeta_completo():
    """PCI DSS 4.2.2, también en los avisos que no usan plantilla."""
    texto = "Tarjeta 4111-1111-1111-1111, cuenta 1234567890123."
    esperado = "Tarjeta ****1111, cuenta 1234567890123."
    assert ocultar_tarjetas(texto) == esperado
    assert _cuota(texto=texto).texto == esperado


def test_la_vista_previa_usa_datos_de_ejemplo():
    asunto, cuerpo = ejemplo(EVENTOS["CUOTA_POR_VENCER"], "{{nombre}}", CUOTA)
    assert asunto == "María Pérez"
    assert "20,00 dólares" in cuerpo and "{{" not in cuerpo
    assert dinero(Decimal("1234567.8")) == "1.234.567,80 dólares"


def test_la_huella_de_los_avisos_anteriores_no_cambia():
    """Reintentar un aviso guardado antes de NOT-I02 no debe dar 409."""
    datos: dict[str, Any] = {
        "clave": "A",
        "evento": "RETIRO",
        "categoria": "INFORMATIVO",
        "asunto": "Retiro",
        "texto": "Se hizo un retiro.",
        "id_cliente": 11,
    }
    anterior = "db115d1900436d8a721fce3f20465c900b824f15271742225fc3db17b9ae97e6"
    assert Aviso(**datos).huella.hex() == anterior
    assert Aviso(**datos, monto=Decimal(1)).huella.hex() != anterior


# --- Aprobación por otra persona ---------------------------------------------------


class Tabla:
    """Las versiones de una combinación, con lo que hace el repositorio."""

    def __init__(self, *filas: dict[str, Any]) -> None:
        self.filas = {f["IdVersion"]: f for f in filas}
        self.archivos: list[dict[str, Any]] = []
        self.turno = True

    def version(self, _conn, id_, *, bloquear=False):
        return dict(self.filas[id_]) if id_ in self.filas else None

    def versiones(self, _conn, id_plantilla, limite=None, antes_de=None):
        filas = [
            f
            for f in self.filas.values()
            if f["IdPlantilla"] == id_plantilla
            and (antes_de is None or f["Numero"] < antes_de)
        ]
        return [
            f | {"Vigente": f["Estado"] == "Aprobada" and f["FinUtc"] is None}
            for f in sorted(filas, key=lambda f: -f["Numero"])
        ][:limite]

    def actuales(self, conn, id_plantilla=5):
        filas = self.versiones(conn, id_plantilla)
        return [f for n, f in enumerate(filas) if n == 0 or f["Vigente"]]

    def actualizar_version(self, _conn, id_, valores):
        self.filas[id_].update(valores)

    def cerrar_vigencias(self, _conn, _id, excepto, inicio):
        for f in self.filas.values():
            if f["IdVersion"] != excepto and f["Estado"] == "Aprobada":
                f["FinUtc"] = max(f["InicioUtc"], inicio)

    def adjuntos(self, _conn, ids):
        return [a for a in self.archivos if a["IdVersion"] in ids]

    def reservar_cuota(self, _conn, _por):
        return self.turno

    def adjuntos_recientes(self, _conn, por, _dias):
        # El doble no lleva horas: todo lo guardado es de estos días
        return sum(
            self.filas[a["IdVersion"]]["CreadoPor"] == por for a in self.archivos
        )

    def quitar_adjunto(self, _conn, id_):
        self.archivos = [a for a in self.archivos if a["IdAdjunto"] != id_]

    def insertar_adjunto(self, _conn, id_, *, nombre, clave, sha256, tamano):
        self.archivos.append(
            {
                "IdVersion": id_,
                "IdAdjunto": len(self.archivos) + 1,
                "Nombre": nombre,
                "Clave": clave,
                "Sha256": sha256,
                "Tamano": tamano,
            }
        )
        return len(self.archivos)

    def plantilla(self, *_):
        return 5

    def ultimo_numero(self, *_):
        estados = [f["Estado"] for f in self.filas.values()]
        return len(self.filas), any(e in ("Borrador", "EnAprobacion") for e in estados)

    def insertar_version(self, _conn, id_plantilla, numero, datos):
        id_ = max(self.filas, default=0) + 1
        self.filas[id_] = _fila(id_, IdPlantilla=id_plantilla, Numero=numero, **datos)
        return id_

    def ahora(self, _conn):
        return LUNES


def _fila(id_: int, **cambios: Any) -> dict[str, Any]:
    return {
        "IdVersion": id_,
        "IdPlantilla": 5,
        "Numero": id_,
        "Evento": "CUOTA_POR_VENCER",
        "Canal": "CORREO",
        "Segmento": "TODOS",
        "Asunto": "Aviso",
        "Cuerpo": CUOTA,
        "VigenciaDesde": None,
        "VigenciaHasta": None,
        "Estado": "Borrador",
        "MotivoRechazo": None,
        "CreadoPor": ID_AUDITORIA,
        "CreadoUtc": LUNES,
        "AprobadoPor": None,
        "AprobadoUtc": None,
        "InicioUtc": None,
        "FinUtc": None,
    } | cambios


VIGENTE = {
    "Estado": "Aprobada",
    "AprobadoPor": 2,
    "AprobadoUtc": LUNES - timedelta(days=9),
    "InicioUtc": LUNES - timedelta(days=9),
}


@pytest.fixture
def tabla(monkeypatch):
    tabla = Tabla(_fila(1, **VIGENTE), _fila(2))
    for nombre in dir(Tabla):
        if not nombre.startswith("_") and hasattr(plantillas_repository, nombre):
            monkeypatch.setattr(plantillas_repository, nombre, getattr(tabla, nombre))
    monkeypatch.setattr(plantillas_service, "_nombres", lambda ids: {1: "Ana Uno"})
    return tabla


OBJETIVO = Objetivo("PlantillaAviso", "2", None)


def _solicitar():
    return plantillas_service.OPERACION.manejador.preparar(
        CONN, OBJETIVO, {}, date(2026, 12, 28)
    )


def test_aprobar_la_version_2_cierra_la_1(tabla):
    plan = _solicitar()
    assert tabla.filas[2]["Estado"] == "EnAprobacion"
    assert (plan.antes["version"], plan.despues["version"]) == (1, 2)
    # Enviarla no cambia la huella: solo la cambia su contenido
    manejador = plantillas_service.OPERACION.manejador
    assert manejador.version(CONN, OBJETIVO) == plan.version
    plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert tabla.filas[1]["FinUtc"] == LUNES
    assert tabla.filas[2]["Estado"] == "Aprobada"
    assert (tabla.filas[2]["InicioUtc"], tabla.filas[2]["FinUtc"]) == (LUNES, None)


def test_la_vigencia_programada_usa_dias_de_ecuador(tabla):
    tabla.filas[2].update(
        VigenciaDesde=date(2027, 1, 1), VigenciaHasta=date(2027, 1, 31)
    )
    _solicitar()
    plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert tabla.filas[2]["InicioUtc"] == datetime(2027, 1, 1, 5)
    assert tabla.filas[2]["FinUtc"] == datetime(2027, 2, 1, 5)
    # La anterior rige hasta entonces
    assert tabla.filas[1]["FinUtc"] == datetime(2027, 1, 1, 5)


def test_quien_la_escribio_no_la_aprueba(tabla, monkeypatch):
    """ASVS 2.3.5."""

    @contextmanager
    def connect():
        yield None

    motor = SimpleNamespace(connect=connect)
    monkeypatch.setattr(plantillas_service, "get_engine", lambda _db: motor)
    validar = plantillas_service.OPERACION.validar_aprobador
    assert validar is not None
    validar(OBJETIVO, 2)
    for intento in (
        lambda: validar(OBJETIVO, ID_AUDITORIA),
        lambda: plantillas_service.aprobar(CONN, OBJETIVO, ID_AUDITORIA),
    ):
        with pytest.raises(HTTPException) as error:
            intento()
        assert _codigo(error) == "APROBADOR_ES_AUTOR"


def test_rechazada_vuelve_a_borrador_con_el_motivo(tabla):
    _solicitar()
    fila = {"IdObjetivo": "2", "Estado": "Rechazada", "Comentario": "Falta el teléfono"}
    plantillas_service.devolver(CONN, fila)
    assert tabla.filas[2]["Estado"] == "Borrador"
    assert tabla.filas[2]["MotivoRechazo"] == "Falta el teléfono"
    plantillas_service.devolver(CONN, fila | {"Comentario": "otra vez"})
    assert tabla.filas[2]["MotivoRechazo"] == "Falta el teléfono"


def test_descartada_en_aprobacion_ya_no_se_puede_aplicar(tabla):
    plan = _solicitar()
    plantillas_service.descartar(CONN, 2)
    manejador = plantillas_service.OPERACION.manejador
    assert manejador.version(CONN, OBJETIVO) != plan.version
    with pytest.raises(HTTPException) as error:
        plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert _codigo(error) == "VERSION_NO_EDITABLE"


def test_una_vigencia_terminada_no_se_aprueba(tabla):
    tabla.filas[2].update(Estado="EnAprobacion", VigenciaHasta=date(2026, 12, 27))
    with pytest.raises(HTTPException) as error:
        plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert _codigo(error) == "VIGENCIA_VENCIDA"


def test_una_vigencia_hasta_el_ultimo_dia_no_desborda(tabla):
    # Una versión enviada antes de esta comprobación
    tabla.filas[2].update(Estado="EnAprobacion", VigenciaHasta=date.max)
    with pytest.raises(HTTPException) as error:
        plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert error.value.status_code == 422
    assert _codigo(error) == "FECHA_FUERA_DE_RANGO"
    assert tabla.filas[2]["Estado"] == "EnAprobacion"
    tabla.filas[2].update(
        VigenciaDesde=date.min, VigenciaHasta=date.max - timedelta(days=1)
    )
    plantillas_service.aprobar(CONN, OBJETIVO, 2)
    assert tabla.filas[2]["InicioUtc"] == LUNES
    assert tabla.filas[2]["FinUtc"] == datetime(9999, 12, 31, 5)


def test_la_operacion_coincide_con_su_migracion():
    operacion = registro_inicial().obtener("NOT-PLANTILLA", "PlantillaAviso")
    sql = _sql("seguridad/202612292201_notificaciones_plantillas.up.sql")
    assert f"'{operacion.codigo}', N'" in sql
    assert (
        f"'cooperativa',\n            N'[\"ADMIN\",\"SUPERVISOR\"]', '{operacion.permiso_aprobacion}'"
        in sql
    )
    assert operacion.roles_ejecucion == {"ADMIN", "SUPERVISOR"}
    for evento in (operacion.evento_ejecucion, "NOT_SUSCRIPCION_REGISTRADA"):
        assert f"('{evento}', 'notificaciones'" in sql


# --- API ---------------------------------------------------------------------------

URL = "/api/v1/notificaciones/plantillas"


class Conexion:
    @contextmanager
    def begin(self):
        yield


@pytest.fixture
def cliente(monkeypatch):
    simular_sesion(app, usuario_con_roles("ADMIN"))
    app.dependency_overrides[cooperativa] = Conexion
    confirmados: list[dict[str, Any]] = []

    @contextmanager
    def auditar(accion, _tabla, _usuario, _ip, _detalle, id_registro=None):
        yield SimpleNamespace(
            id_registro=id_registro,
            confirmar=lambda _c, cambios=None: confirmados.append(
                {"accion": accion, "cambios": cambios}
            ),
        )

    for modulo in (plantillas_router, preferencias_router):
        monkeypatch.setattr(modulo, "auditar", auditar)
    prueba = TestClient(app)
    cast(Any, prueba).confirmados = confirmados
    yield prueba
    app.dependency_overrides.clear()


def test_crear_editar_y_descartar_un_borrador(cliente, tabla):
    datos = {"asunto": "Aviso", "cuerpo": CUOTA}
    combinacion = {
        "evento": "CUOTA_POR_VENCER",
        "canal": "CORREO",
        "tipoCliente": "TODOS",
    }
    assert (
        cliente.post(f"{URL}/versiones", json=datos | combinacion).json()["code"]
        == "BORRADOR_EXISTENTE"
    )
    editada = cliente.put(f"{URL}/versiones/2", json=datos | {"asunto": "Nuevo"})
    assert editada.json()["versiones"][0]["asunto"] == "Nuevo"
    assert editada.headers["cache-control"] == "no-store"
    descartada = cliente.post(f"{URL}/versiones/2/descarte").json()
    assert descartada["versionAbierta"] is None and descartada["versionVigente"] == 1
    creada = cliente.post(f"{URL}/versiones", json=datos | combinacion)
    assert creada.status_code == 201
    version = creada.json()["versiones"][0]
    assert (version["numero"], version["creadoPor"], version["esPropia"]) == (
        3,
        "Ana Uno",
        True,
    )
    assert [c["accion"] for c in cliente.confirmados] == [
        "NOT_PLANTILLA_EDITADA",
        "NOT_PLANTILLA_DESCARTADA",
        "NOT_PLANTILLA_CREADA",
    ]
    assert cliente.get(URL).json()[0]["estadoAbierta"] == "Borrador"
    assert cliente.get(f"{URL}/99").status_code == 404


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"cuerpo": "Sin la baja"}, 422),
        ({"asunto": "Uno\nDos"}, 400),
        ({"cuerpo": "a\x00b {{baja}}"}, 400),
        ({"vigenciaHasta": "2020-01-01"}, 422),
        ({"vigenciaDesde": "2027-02-01", "vigenciaHasta": "2027-01-01"}, 400),
        ({"creadoPor": 9}, 400),
        ({"vigenciaHasta": "9999-12-31"}, 422),
        # nvarchar cuenta dos unidades por emoji
        ({"asunto": "\U0001f600" * 76}, 400),
        ({"cuerpo": "\U0001f600" * 1000 + "{{baja}}"}, 400),
    ],
)
def test_un_borrador_invalido_no_se_guarda(cliente, tabla, cambios, codigo):
    datos = {"asunto": "Aviso", "cuerpo": CUOTA} | cambios
    assert cliente.put(f"{URL}/versiones/2", json=datos).status_code == codigo
    assert tabla.filas[2]["Asunto"] == "Aviso" and tabla.filas[2]["Cuerpo"] == CUOTA


def test_un_borrador_ajeno_no_se_edita_ni_se_envia(cliente, tabla):
    tabla.filas[2]["CreadoPor"] = 9
    datos = {"asunto": "Aviso", "cuerpo": CUOTA}
    respuesta = cliente.put(f"{URL}/versiones/2", json=datos)
    assert (respuesta.status_code, respuesta.json()["code"]) == (403, "BORRADOR_AJENO")
    with pytest.raises(HTTPException) as error:
        plantillas_service.exigir_enviable(CONN, 2, ID_AUDITORIA)
    assert _codigo(error) == "BORRADOR_AJENO"


def test_enviar_a_aprobar_usa_la_cola(cliente, tabla, monkeypatch):
    pedidos = []
    cola = SimpleNamespace(solicitar=lambda *a: pedidos.append(a) or 77)
    monkeypatch.setattr(plantillas_router.aprobaciones, "actual", lambda _u: "actor")
    monkeypatch.setattr(plantillas_router.aprobaciones, "servicio", lambda: cola)
    monkeypatch.setattr(plantillas_router.aprobaciones, "contexto", lambda *_: None)
    respuesta = cliente.post(f"{URL}/versiones/2/solicitud")
    assert (respuesta.status_code, respuesta.json()["idSolicitud"]) == (202, 77)
    assert pedidos[0][1:3] == ("NOT-PLANTILLA", OBJETIVO)


# REQ asvs 15.2.2
def test_las_versiones_se_leen_por_partes_y_la_vigente_siempre_esta(cliente, tabla):
    for id_ in range(2, 46):
        tabla.filas[id_] = _fila(id_, Estado="Descartada")
    tabla.filas[45]["Estado"] = "Borrador"

    primera = cliente.get(f"{URL}/5").json()
    numeros = [v["numero"] for v in primera["versiones"]]
    assert numeros == [*range(45, 25, -1), 1]
    assert (primera["versionVigente"], primera["versionAbierta"]) == (1, 45)
    assert primera["antesDe"] == 26

    segunda = cliente.get(f"{URL}/5", params={"antesDe": 26}).json()
    assert [v["numero"] for v in segunda["versiones"]] == [*range(25, 5, -1)]
    assert (segunda["versionVigente"], segunda["antesDe"]) == (1, 6)

    ultima = cliente.get(f"{URL}/5", params={"antesDe": 6}).json()
    assert [v["numero"] for v in ultima["versiones"]] == [5, 4, 3, 2, 1]
    assert ultima["antesDe"] is None


@pytest.mark.parametrize("consulta", ["antesDe=0", "antesDe=a", "antesDe=2&antesDe=3"])
def test_un_corte_de_versiones_invalido_se_rechaza(cliente, tabla, consulta):
    assert cliente.get(f"{URL}/5?{consulta}").status_code == 400


def test_vista_previa_y_catalogo(cliente):
    datos = {"evento": "CUOTA_POR_VENCER", "canal": "SMS", "asunto": "A", "cuerpo": "X"}
    vista = cliente.post(f"{URL}/vista-previa", json=datos).json()
    assert vista["cuerpo"] == "X" and len(vista["observaciones"]) == 1
    datos["evento"] = "OTRO"
    assert cliente.post(f"{URL}/vista-previa", json=datos).status_code == 422
    eventos = cliente.get(f"{URL}/catalogo").json()["eventos"]
    assert {e["codigo"] for e in eventos if not e["obligatorio"]} == {
        "CUOTA_POR_VENCER",
        "DOCUMENTO_VENCIDO",
        "TARJETA_VENCIDA",
        "CAMPANA_COMERCIAL",
    }


def test_un_asunto_de_emojis_que_cabe_se_guarda(cliente, tabla):
    datos = {"asunto": "\U0001f600" * 75, "cuerpo": CUOTA}
    assert cliente.put(f"{URL}/versiones/2", json=datos).status_code == 200


def test_la_vista_previa_no_admite_campos_de_mas(cliente):
    datos = {"evento": "CUOTA_POR_VENCER", "canal": "SMS", "asunto": "A", "cuerpo": "X"}
    otra = cliente.post(f"{URL}/vista-previa", json=datos | {"idEntidad": 2})
    assert otra.status_code == 400


def test_un_texto_con_caracteres_especiales_vuelve_igual_como_json(cliente):
    texto = 'Dijo "sí" \\ no </script> &lt; %41 %2541'
    datos = {
        "evento": "CUOTA_POR_VENCER",
        "canal": "CORREO",
        "asunto": texto,
        "cuerpo": texto,
    }
    respuesta = cliente.post(f"{URL}/vista-previa", json=datos)
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"] == "application/json"
    # Ni se decodifica ni cambia la estructura de la respuesta
    cuerpo = json.loads(respuesta.content)
    assert set(cuerpo) == {"asunto", "cuerpo", "observaciones"}
    assert (cuerpo["asunto"], cuerpo["cuerpo"]) == (texto, texto)


@pytest.mark.parametrize("ruta", ["", "/catalogo"])
def test_las_listas_de_plantillas_no_admiten_parametros(cliente, tabla, ruta):
    assert cliente.get(f"{URL}{ruta}").status_code == 200
    respuesta = cliente.get(f"{URL}{ruta}", params={"idEntidad": 2})
    assert (respuesta.status_code, respuesta.json()["code"]) == (
        400,
        "PARAMETRO_INVALIDO",
    )
    # Quien no puede consultar recibe 403, no el detalle de los parámetros
    simular_sesion(app, usuario_con_roles("CAJERO"))
    assert cliente.get(f"{URL}{ruta}", params={"x": 1}).status_code == 403


def test_otra_agencia_no_administra_plantillas(cliente, tabla, monkeypatch):
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _id: False)
    datos = {"asunto": "Otro", "cuerpo": CUOTA}
    for respuesta in (
        cliente.get(URL, params={"x": 1}),
        cliente.get(f"{URL}/5"),
        cliente.put(f"{URL}/versiones/2", json=datos),
    ):
        assert (respuesta.status_code, respuesta.json()["code"]) == (
            403,
            "ACCESO_EXCLUSIVO_MATRIZ",
        )
    assert tabla.filas[2]["Asunto"] == "Aviso"


@pytest.mark.parametrize("rol", ["CAJERO", "ASESOR", "AUDITOR"])
def test_solo_administracion_edita_plantillas(cliente, rol):
    simular_sesion(app, usuario_con_roles(rol))
    assert cliente.post(f"{URL}/versiones/2/descarte").status_code == 403


# --- Adjuntos ----------------------------------------------------------------------

PDF = {"archivo": ("tarifas.pdf", b"%PDF-1.4 prueba", "application/pdf")}


class Almacen:
    def __init__(self) -> None:
        self.guardados: dict[str, bytes] = {}

    def guardar(self, contenido, *, origen, tipos, analisis_adicional):
        assert tipos == ("application/pdf",)
        analisis_adicional(contenido)
        clave = f"clave{len(self.guardados)}"
        self.guardados[clave] = contenido
        return SimpleNamespace(clave=clave, sha256="a" * 64, tamano=len(contenido))

    def leer(self, clave):
        if clave not in self.guardados:
            raise service.ErrorDocumento
        return SimpleNamespace(
            contenido=self.guardados[clave], tipo_contenido="application/pdf"
        )

    def eliminar(self, clave):
        del self.guardados[clave]


@pytest.fixture
def almacen(monkeypatch):
    almacen = Almacen()
    for modulo in (plantillas_router, plantillas_service, service):
        monkeypatch.setattr(modulo, "obtener_servicio", lambda: almacen)
    monkeypatch.setattr(plantillas_service, "analizar_clamav", lambda _c: None)
    return almacen


@pytest.mark.parametrize(
    ("error", "estado", "codigo"),
    [
        (ArchivoRechazado("VIRUS"), 422, "ARCHIVO_RECHAZADO"),
        (AnalisisNoDisponible(), 503, "ANALISIS_NO_DISPONIBLE"),
    ],
)
def test_un_adjunto_pasa_por_el_antivirus(
    cliente, tabla, almacen, monkeypatch, error, estado, codigo
):
    """K-SEG-34: sin un veredicto limpio no se guarda."""

    def analizar(_contenido):
        raise error

    monkeypatch.setattr(plantillas_service, "analizar_clamav", analizar)
    respuesta = cliente.post(f"{URL}/versiones/2/adjuntos", files=PDF)
    assert (respuesta.status_code, respuesta.json()["code"]) == (estado, codigo)
    assert almacen.guardados == {} and tabla.archivos == []


def test_subir_descargar_y_quitar_un_adjunto(cliente, tabla, almacen):
    ruta = f"{URL}/versiones/2/adjuntos"
    subida = cliente.post(ruta, files=PDF)
    assert subida.status_code == 201
    adjunto = subida.json()["versiones"][0]["adjuntos"][0]
    assert adjunto["nombre"] == "tarifas.pdf" and "clave" not in adjunto
    descarga = cliente.get(f"{ruta}/1/contenido")
    assert descarga.content == b"%PDF-1.4 prueba"
    assert descarga.headers["content-disposition"].startswith("attachment")
    assert descarga.headers["cache-control"] == "no-store"
    assert cliente.get(f"{ruta}/9/contenido").status_code == 404
    assert cliente.delete(f"{ruta}/1").json()["versiones"][0]["adjuntos"] == []
    assert almacen.guardados == {}


def test_subir_un_adjunto_no_consulta_servicios_externos(cliente, tabla, monkeypatch):
    """Con el servicio de documentos real: aun con clave de reputación, nada sale."""
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(
        almacen, bytes(32), max_bytes=carga.MAX_BYTES, id_entidad=1
    )
    for modulo in (plantillas_router, plantillas_service):
        monkeypatch.setattr(modulo, "obtener_servicio", lambda: servicio)
    monkeypatch.setattr(plantillas_service, "analizar_clamav", lambda _c: None)
    monkeypatch.setattr(analisis, "_clave_reputacion", lambda: "clave-ficticia")
    salientes: list[Any] = []
    monkeypatch.setattr(analisis.httpx, "get", lambda *a, **_: salientes.append(a))
    pdf = DocumentoPdf("Tarifas").contenido()
    archivo = {"archivo": ("tarifas.pdf", pdf, "application/pdf")}
    respuesta = cliente.post(f"{URL}/versiones/2/adjuntos", files=archivo)
    assert salientes == []
    assert respuesta.status_code == 201 and len(almacen.documentos) == 1


def test_lo_rechazado_queda_en_el_log_sin_el_dato(
    cliente, tabla, almacen, monkeypatch, caplog
):
    def sin_antivirus(_contenido):
        raise AnalisisNoDisponible()

    monkeypatch.setattr(plantillas_service, "analizar_clamav", sin_antivirus)
    caplog.set_level(logging.INFO)
    dato = "dato-rechazado-77"
    version = f"{URL}/versiones/2"
    archivo = {"archivo": (f"{dato}.pdf", b"%PDF-1.4 " + dato.encode())}

    def editar(asunto, cuerpo):
        datos = {"asunto": asunto, "cuerpo": cuerpo}
        return cliente.put(version, json=datos).status_code

    assert editar(f"{dato}\nDos", CUOTA) == 400
    assert editar("Aviso", f"{dato} sin la baja") == 422
    assert cliente.post(f"{version}/adjuntos", files=archivo).status_code == 503
    monkeypatch.setitem(ritmo.POR_MINUTO, "acciones", 1)
    assert editar("Aviso", f"{dato} {{{{baja}}}}") == 429

    peticiones = [r.getMessage() for r in caplog.records if r.name == "app.peticiones"]
    for estado in (400, 422, 503, 429):
        assert any(f"status={estado} " in m for m in peticiones), estado
    for estado, codigo in (
        (422, "PLANTILLA_NO_VALIDA"),
        (503, "ANALISIS_NO_DISPONIBLE"),
        (429, "DEMASIADAS_SOLICITUDES"),
    ):
        assert f"operacion rechazada status={estado} code={codigo}" in caplog.messages
    assert dato not in caplog.text


def test_un_adjunto_que_no_se_registra_no_queda_guardado(
    cliente, tabla, almacen, monkeypatch
):
    def falla(*_, **__):
        raise HTTPException(409)

    monkeypatch.setattr(plantillas_repository, "insertar_adjunto", falla)
    assert cliente.post(f"{URL}/versiones/2/adjuntos", files=PDF).status_code == 409
    assert almacen.guardados == {}


def test_los_adjuntos_tienen_limites(cliente, tabla, almacen, monkeypatch):
    ruta = f"{URL}/versiones/2/adjuntos"
    monkeypatch.setattr(carga, "MAX_BYTES", 10)
    monkeypatch.setattr(carga, "_ENVOLTURA", 500)
    assert cliente.post(ruta, files=PDF).status_code == 413
    grande = {"archivo": ("a.pdf", b"x" * 1000, "application/pdf")}
    assert cliente.post(ruta, files=grande).status_code == 413
    assert cliente.post(ruta, json={}).status_code == 422
    assert cliente.post(ruta, files={"otro": PDF["archivo"]}).status_code == 422
    monkeypatch.setattr(carga, "MAX_BYTES", 1000)
    tabla.filas[2]["Canal"] = "SMS"
    assert cliente.post(ruta, files=PDF).json()["code"] == "CANAL_SIN_ADJUNTOS"
    tabla.filas[2]["Canal"] = "CORREO"
    tabla.archivos = [{"IdVersion": 2}] * 3
    assert cliente.post(ruta, files=PDF).json()["code"] == "LIMITE_ADJUNTOS"


# REQ asvs 5.2.4
def test_cada_persona_tiene_una_cuota_de_archivos(cliente, tabla, almacen):
    ruta = f"{URL}/versiones/2/adjuntos"
    for id_ in range(3, 3 + carga.MAX_POR_PERSONA):
        tabla.filas[id_] = _fila(id_, Estado="Descartada")
        tabla.insertar_adjunto(
            None, id_, nombre="a.pdf", clave=f"k{id_}", sha256="a", tamano=1
        )
    rechazada = cliente.post(ruta, files=PDF)
    assert (rechazada.status_code, rechazada.json()["code"]) == (409, "CUOTA_ADJUNTOS")
    # Se rechaza antes de analizar y guardar el archivo
    assert almacen.guardados == {}
    # Lo que subió otra persona no cuenta
    tabla.filas[3]["CreadoPor"] = 999
    assert cliente.post(ruta, files=PDF).status_code == 201
    # Con el cupo lleno otra vez, quitar uno del borrador lo libera
    assert cliente.post(ruta, files=PDF).json()["code"] == "CUOTA_ADJUNTOS"
    adjunto = tabla.adjuntos(None, [2])[0]["IdAdjunto"]
    assert cliente.delete(f"{ruta}/{adjunto}").status_code == 200
    assert cliente.post(ruta, files=PDF).status_code == 201


# REQ asvs 5.2.4
def test_dos_cargas_a_la_vez_no_pasan_de_la_cuota(cliente, tabla, almacen):
    """Sin turno no se cuenta ni se guarda."""
    tabla.turno = False
    respuesta = cliente.post(f"{URL}/versiones/2/adjuntos", files=PDF)
    assert (respuesta.status_code, respuesta.json()["code"]) == (409, "CARGA_EN_CURSO")
    assert almacen.guardados == {} and tabla.archivos == []


@pytest.mark.parametrize(
    "nombre", ["tarifas.exe", "tarifas", ".pdf", "tarifas.pdf.exe", "a" * 80 + ".exe"]
)
def test_un_adjunto_exige_la_extension_pdf(cliente, tabla, almacen, nombre):
    archivo = {"archivo": (nombre, PDF["archivo"][1], "application/pdf")}
    respuesta = cliente.post(f"{URL}/versiones/2/adjuntos", files=archivo)
    assert (respuesta.status_code, respuesta.json()["code"]) == (422, "CARGA_INVALIDA")
    assert almacen.guardados == {} and tabla.archivos == []


# REQ asvs 5.4.1
@pytest.mark.parametrize(
    ("nombre", "guardado"),
    [
        ("%2e%2e/tarifas\u202efdp.pdf", "tarifasfdp.pdf"),
        ("../../etc/tarifas.pdf", "tarifas.pdf"),
        ("..\\..\\tarifas.PDF", "tarifas.PDF"),
        ("a" * 90 + ".pdf", "a" * 71 + ".pdf"),
    ],
)
def test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension(
    cliente, tabla, almacen, nombre, guardado
):
    archivo = {"archivo": (nombre, PDF["archivo"][1], "application/pdf")}
    ruta = f"{URL}/versiones/2/adjuntos"
    assert cliente.post(ruta, files=archivo).status_code == 201
    assert tabla.archivos[0]["Nombre"] == guardado
    assert list(almacen.guardados) == ["clave0"]  # la clave no sale del nombre
    descarga = cliente.get(f"{ruta}/1/contenido")
    # Al descargar, la extensión la pone el tipo detectado
    esperado = f'attachment; filename="{guardado[:-4]}.pdf"'
    assert descarga.headers["content-disposition"] == esperado


def test_el_contrato_declara_los_limites_del_adjunto():
    ruta = f"{URL}/versiones/{{idVersion}}/adjuntos"
    cuerpo = app.openapi()["paths"][ruta]["post"]["requestBody"]["content"]
    formulario = cuerpo["multipart/form-data"]
    assert formulario["encoding"]["archivo"]["contentType"] == "application/pdf"
    descripcion = formulario["schema"]["properties"]["archivo"]["description"]
    assert f"{carga.MAX_BYTES // 1024**2} MB" in descripcion
    assert f"hasta {carga.MAX_ADJUNTOS} " in descripcion


@pytest.mark.parametrize("disponible", [True, False])
def test_el_correo_lleva_el_adjunto_o_cede_a_otro_canal(
    base,  # noqa: F811
    enviados,
    almacen,
    monkeypatch,
    disponible,
):
    base.preferencia = ["CORREO"]
    base.plantillas = [_version("CUOTA_POR_VENCER", CUOTA, Canal="CORREO")]
    monkeypatch.setattr(
        plantillas_repository,
        "adjuntos",
        lambda _c, _ids: [{"Nombre": "a.pdf", "Clave": "k"}],
    )
    if disponible:
        almacen.guardados["k"] = b"pdf"
    service.encolar(base, _cuota())
    _correr(base)
    assert base.estado() == ("Entregado", None)
    if disponible:
        assert [a.contenido for a in enviados["CORREO"].adjuntos] == [b"pdf"]
    else:
        assert base.intentos_[0]["detalle"] == "ADJUNTO_NO_DISPONIBLE"
        assert base.historia()[-1] == ("SMS", "Entregado")


# --- Preferencias del cliente ------------------------------------------------------

PREF = "/api/v1/notificaciones/clientes/11"


@pytest.fixture
def ficha(monkeypatch):
    """Lo guardado de los clientes de una sola entidad: el 22 es de otra."""
    estado: dict[str, Any] = {"filas": {}, "historial": []}
    datos = preferencias.datos
    persona = {
        "TipoCliente": "Natural",
        "Nombres": "Ana",
        "Apellidos": "Prueba",
        "RazonSocial": None,
        "FechaNacimiento": date(1990, 1, 1),
    }
    estado["persona"] = persona
    monkeypatch.setattr(preferencias, "relacion_vigente", lambda *_: None)
    monkeypatch.setattr(preferencias, "regla_empresarial_vigente", lambda *_: None)
    monkeypatch.setattr(
        plantillas_repository, "persona", lambda _c, i: persona if i == 11 else None
    )
    monkeypatch.setattr(
        preferencias.repository, "bloquear_cobranza", lambda _c, i: i == 11
    )
    monkeypatch.setattr(preferencias.repository, "ahora", lambda _c: LUNES)
    monkeypatch.setattr(datos, "preferencias", lambda _c, _i: dict(estado["filas"]))
    monkeypatch.setattr(
        datos, "guardar", lambda _c, _i, canal, v: estado["filas"].update({canal: v})
    )
    monkeypatch.setattr(datos, "historial", lambda _c, _i: estado["historial"])

    def ultima(_c, _i, tipo):
        propias = [h for h in estado["historial"] if h["TipoEnvio"] == tipo]
        return propias[0]["Accion"] if propias else None

    def version(_c, _i, tipo):
        propias = [h for h in estado["historial"] if h["TipoEnvio"] == tipo]
        return propias[0]["VersionTexto"] if propias else None

    def registrar(_c, _i, *, tipo, accion, medio, referencia, por, **autorizacion):
        estado["historial"].insert(
            0,
            {
                "TipoEnvio": tipo,
                "Accion": accion,
                "Medio": medio,
                "Referencia": referencia,
                "VersionTexto": autorizacion["version_texto"],
                "Otorgante": autorizacion["otorgante"],
                "IdRepresentante": autorizacion["id_representante"],
                "RegistradoUtc": LUNES,
            },
        )

    def altas(_c, _i, tipo):
        # El doble no lleva horas: todo lo guardado es del último día
        return sum(
            h["TipoEnvio"] == tipo and h["Accion"] == "ALTA"
            for h in estado["historial"]
        )

    monkeypatch.setattr(datos, "altas_recientes", altas)
    monkeypatch.setattr(datos, "ultima_accion", ultima)
    monkeypatch.setattr(datos, "version_aceptada", version)
    monkeypatch.setattr(datos, "registrar", registrar)
    return estado


def test_el_minimo_guardado_se_ve_al_reabrir_y_se_puede_probar(
    cliente, ficha, eventos_auditados
):
    simular_sesion(app, usuario_con_roles("ASESOR"))
    edicion = {
        "canales": ["CORREO", "SMS"],
        "horaDesde": "08:00",
        "horaHasta": "20:00",
        "montoMinimo": 100,
    }
    assert cliente.put(f"{PREF}/preferencias", json=edicion).status_code == 200
    vista = cliente.get(f"{PREF}/preferencias").json()
    assert (vista["montoMinimo"], vista["horaDesde"]) == (100, "08:00:00")
    assert vista["canales"] == ["SMS", "CORREO"]
    nombres = {o["evento"] for o in vista["obligatorios"]}
    assert nombres == {
        e.codigo for e in EVENTOS.values() if e.categoria in OBLIGATORIAS
    }
    cambios = cliente.confirmados[0]["cambios"]
    assert (cambios["antes"]["montoMinimo"], cambios["despues"]["montoMinimo"]) == (
        None,
        "100",
    )
    assert "Ana" not in str(cambios)
    assert eventos_auditados[-1].accion == "NOT_PREFERENCIAS_CONSULTADAS"

    def probar(evento, monto):
        cuerpo = {"evento": evento, "monto": monto}
        return cliente.post(f"{PREF}/preferencias/simulacion", json=cuerpo).json()

    assert probar("CUOTA_POR_VENCER", 20)["motivo"] == "MONTO_MENOR_AL_MINIMO"
    assert probar("CUOTA_POR_VENCER", 150)["canales"] == ["SMS", "CORREO"]
    retiro = probar("MOVIMIENTO_DEBITO", 20)
    assert retiro["seEnvia"] and retiro["obligatorio"]


@pytest.mark.parametrize(
    "cambios",
    [
        {"canales": []},
        {"canales": ["SMS", "SMS"]},
        {"canales": ["FAX"]},
        {"horaDesde": "08:00"},
        {"horaDesde": "08:00", "horaHasta": "08:00"},
        {"montoMinimo": 0},
        {"montoMinimo": 1.234},
        {"idCliente": 12},
        {"version": ""},
    ],
)
def test_unas_preferencias_invalidas_no_se_guardan(cliente, ficha, cambios):
    datos = {"canales": ["SMS"]} | cambios
    assert cliente.put(f"{PREF}/preferencias", json=datos).status_code == 400
    assert ficha["filas"] == {}


def _guardar(cliente, **cambios):
    datos = {"canales": ["SMS"], "montoMinimo": 100} | cambios
    return cliente.put(f"{PREF}/preferencias", json=datos)


def test_no_se_pisa_un_cambio_de_otra_persona(cliente, ficha):
    leida = cliente.get(f"{PREF}/preferencias")
    assert leida.headers["cache-control"] == "no-store"
    version = leida.json()["version"]
    guardada = _guardar(cliente, version=version)
    assert guardada.status_code == 200 and guardada.json()["version"] != version
    filas = dict(ficha["filas"])
    confirmados = len(cliente.confirmados)
    # Quien leyó antes todavía tiene la versión anterior
    vieja = _guardar(cliente, version=version, canales=["CORREO"])
    assert (vieja.status_code, vieja.json()["code"]) == (409, "PREFERENCIAS_CAMBIADAS")
    assert vieja.json()["traceId"] == vieja.headers["X-Request-Id"]
    assert ficha["filas"] == filas and len(cliente.confirmados) == confirmados
    vigente = guardada.json()["version"]
    assert _guardar(cliente, version=vigente, canales=["CORREO"]).status_code == 200
    # Sin versión se guarda sin comparar
    assert _guardar(cliente).status_code == 200


def test_la_version_se_compara_con_el_cliente_ya_bloqueado(ficha, monkeypatch):
    pasos = []
    leer = preferencias.datos.preferencias
    monkeypatch.setattr(
        preferencias.repository,
        "bloquear_cobranza",
        lambda *_: pasos.append("bloquear") or True,
    )
    monkeypatch.setattr(
        preferencias.datos,
        "preferencias",
        lambda *a: pasos.append("leer") or leer(*a),
    )
    with pytest.raises(HTTPException) as error:
        preferencias.guardar(
            CONN,
            11,
            canales=["SMS"],
            hora_desde=None,
            hora_hasta=None,
            monto_minimo=None,
            por=1,
            version="otra",
        )
    assert _codigo(error) == "PREFERENCIAS_CAMBIADAS"
    assert pasos == ["bloquear", "leer"] and ficha["filas"] == {}


def test_la_version_depende_solo_de_canales_horas_y_monto(cliente, ficha):
    def version() -> str:
        return cliente.get(f"{PREF}/preferencias").json()["version"]

    inicial = version()
    ficha["filas"] = _pref(MontoMinimo=Decimal(100))
    con_monto = version()
    ficha["filas"] = _pref(MontoMinimo=Decimal("100.00"), ActualizadoUtc=LUNES)
    assert version() == con_monto != inicial
    _suscribir(cliente, "INFORMATIVO", "BAJA")
    assert version() == con_monto
    vistas = {inicial, con_monto}
    for cambios in (
        {"MontoMinimo": Decimal("100.01")},
        {"Activo": False},
        {"HoraDesde": time(8), "HoraHasta": time(20)},
    ):
        ficha["filas"] = _pref(**cambios)
        assert version() not in vistas
        vistas.add(version())


@pytest.mark.parametrize(
    ("ruta", "datos"),
    [
        (
            "suscripciones",
            {"tipo": "INFORMATIVO", "accion": "BAJA", "medio": "OFICINA"},
        ),
        ("preferencias/simulacion", {"evento": "CUOTA_POR_VENCER"}),
    ],
)
def test_un_campo_de_mas_no_se_acepta(cliente, ficha, ruta, datos):
    respuesta = cliente.post(f"{PREF}/{ruta}", json=datos | {"idEntidad": 2})
    assert respuesta.status_code == 400 and ficha["historial"] == []
    assert cliente.post(f"{PREF}/{ruta}", json=datos).status_code in (200, 201)


def test_la_referencia_y_la_version_del_texto_caben_en_su_columna(cliente, ficha):
    emoji = "\U0001f600"
    assert _suscribir(cliente, "COMERCIAL", "ALTA", emoji * 51).status_code == 400
    larga = _suscribir(cliente, "COMERCIAL", "ALTA", versionTexto=emoji * 41)
    assert larga.status_code == 400 and ficha["historial"] == []
    justa = _suscribir(
        cliente, "COMERCIAL", "ALTA", emoji * 50, versionTexto=emoji * 40
    )
    assert justa.status_code == 201


class _Transaccion:
    """Una conexión que deshace lo guardado si algo falla, y sin bandeja de eventos."""

    def __init__(self, leer, reponer) -> None:
        self.leer, self.reponer, self.abierta = leer, reponer, False

    def in_transaction(self) -> bool:
        return self.abierta

    @contextmanager
    def begin(self):
        antes = json.dumps(self.leer(), default=str)
        copia = {k: dict(v) for k, v in self.leer().items()}
        self.abierta = True
        try:
            yield
        except BaseException:
            assert json.dumps(self.leer(), default=str) != antes, (
                "no se llegó a guardar"
            )
            self.reponer(copia)
            raise
        finally:
            self.abierta = False

    def execute(self, sql, _params=None):
        assert "Auditoria.EventoPendiente" in str(sql)
        raise RuntimeError("bandeja no disponible")


@pytest.fixture
def sin_bandeja(ficha, tabla):
    """`auditar` real: el evento de éxito no se puede guardar."""
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def test_sin_su_evento_no_se_guardan_las_preferencias(
    sin_bandeja, ficha, eventos_auditados
):
    conn = _Transaccion(lambda: ficha["filas"], lambda f: ficha.update(filas=f))
    app.dependency_overrides[cooperativa] = lambda: conn
    assert _guardar(sin_bandeja).status_code == 500
    assert ficha["filas"] == {}
    assert [(e.accion, e.resultado) for e in eventos_auditados] == [
        ("NOT_PREFERENCIAS_EDITADAS", "Fallido")
    ]


def test_sin_su_evento_no_se_edita_la_plantilla(sin_bandeja, tabla, eventos_auditados):
    conn = _Transaccion(lambda: tabla.filas, lambda f: setattr(tabla, "filas", f))
    app.dependency_overrides[cooperativa] = lambda: conn
    datos = {"asunto": "Nuevo", "cuerpo": CUOTA}
    respuesta = sin_bandeja.put(f"{URL}/versiones/2", json=datos)
    assert respuesta.status_code == 500 and tabla.filas[2]["Asunto"] == "Aviso"
    assert [(e.accion, e.resultado) for e in eventos_auditados] == [
        ("NOT_PLANTILLA_EDITADA", "Fallido")
    ]


def _suscribir(
    cliente, tipo, accion, referencia: str | None = "Formulario 12", **cambios
):
    datos = {"tipo": tipo, "accion": accion, "medio": "OFICINA"}
    if referencia:
        datos["referencia"] = referencia
    if tipo == "COMERCIAL" and accion in ("ALTA", "CONFIRMACION"):
        datos["otorgante"] = "TITULAR"
        if accion == "ALTA":
            datos["versionTexto"] = "Promociones v1"
    datos = {k: v for k, v in (datos | cambios).items() if v is not None}
    return cliente.post(f"{PREF}/suscripciones", json=datos)


def test_alta_confirmacion_y_baja_dejan_constancia(cliente, ficha):
    """K-FIR-20."""
    assert _suscribir(cliente, "COMERCIAL", "CONFIRMACION").status_code == 409
    assert _suscribir(cliente, "COMERCIAL", "ALTA", None).status_code == 422
    alta = _suscribir(cliente, "COMERCIAL", "ALTA").json()["suscripciones"][1]
    assert (alta["activa"], alta["acciones"]) == (
        False,
        ["CONFIRMACION", "BAJA", "OPOSICION"],
    )
    confirmada = _suscribir(cliente, "COMERCIAL", "CONFIRMACION").json()
    assert confirmada["suscripciones"][1]["activa"]
    # La baja no pide ningún requisito
    baja = _suscribir(cliente, "COMERCIAL", "BAJA", None).json()
    assert not baja["suscripciones"][1]["activa"]
    assert [h["accion"] for h in baja["historial"]] == ["BAJA", "CONFIRMACION", "ALTA"]
    assert _suscribir(cliente, "INFORMATIVO", "OPOSICION").status_code == 201
    simulada = cliente.post(
        f"{PREF}/preferencias/simulacion", json={"evento": "CUOTA_POR_VENCER"}
    ).json()
    assert simulada["motivo"] == "BAJA_DEL_CLIENTE"
    assert _suscribir(cliente, "INFORMATIVO", "ALTA", None).status_code == 201


# REQ asvs 2.4.1
def test_las_altas_tienen_un_maximo_diario_y_la_baja_nunca_se_frena(cliente, ficha):
    """El historial de un cliente no crece sin límite."""
    for _ in range(preferencias.MAX_ALTAS):
        assert _suscribir(cliente, "COMERCIAL", "ALTA").status_code == 201
        assert _suscribir(cliente, "COMERCIAL", "BAJA", None).status_code == 201
    guardado = len(ficha["historial"])
    rechazada = _suscribir(cliente, "COMERCIAL", "ALTA")
    assert (rechazada.status_code, rechazada.json()["code"]) == (
        409,
        "DEMASIADAS_ALTAS",
    )
    assert len(ficha["historial"]) == guardado
    # El otro tipo de envío lleva su propia cuenta, y oponerse siempre se puede
    assert _suscribir(cliente, "INFORMATIVO", "BAJA", None).status_code == 201
    assert _suscribir(cliente, "INFORMATIVO", "ALTA", None).status_code == 201
    assert _suscribir(cliente, "COMERCIAL", "OPOSICION", None).status_code == 201


def _simular(cliente):
    return cliente.post(
        f"{PREF}/preferencias/simulacion", json={"evento": "CUOTA_POR_VENCER"}
    )


# REQ asvs 2.4.1
def test_el_ritmo_se_cuenta_por_persona(cliente, ficha, monkeypatch):
    """Quien se excede no frena a su oficina."""
    ahora = [1000.0]
    monkeypatch.setattr(ritmo.contador, "_reloj", lambda: ahora[0])
    for _ in range(ritmo.POR_MINUTO["acciones"]):
        assert _simular(cliente).status_code == 200
    frenada = _simular(cliente)
    assert (frenada.status_code, frenada.json()["code"]) == (
        429,
        "DEMASIADAS_SOLICITUDES",
    )
    assert frenada.headers["retry-after"] == "60"
    assert _suscribir(cliente, "INFORMATIVO", "BAJA", None).status_code == 201
    assert _suscribir(cliente, "INFORMATIVO", "ALTA", None).status_code == 429

    # Otra persona, o la misma en otra entidad, lleva su propia cuenta
    for cambio in ({"id_usuario": "user_otra"}, {"id_organizacion": "org_otra"}):
        simular_sesion(app, replace(usuario_con_roles("ADMIN"), **cambio))
        assert _simular(cliente).status_code == 200

    simular_sesion(app, usuario_con_roles("ADMIN"))
    ahora[0] += 60
    assert _simular(cliente).status_code == 200


# REQ asvs 2.4.1
def test_confirmar_una_autorizacion_tambien_cuenta(cliente, ficha):
    assert _suscribir(cliente, "COMERCIAL", "ALTA").status_code == 201
    for _ in range(ritmo.POR_MINUTO["acciones"] - 1):
        assert _simular(cliente).status_code == 200
    assert _suscribir(cliente, "COMERCIAL", "CONFIRMACION").status_code == 429


# REQ asvs 2.4.1
def test_recorrer_las_preferencias_de_muchos_clientes_tiene_un_maximo(cliente, ficha):
    for _ in range(ritmo.POR_MINUTO["consultas"]):
        assert cliente.get(f"{PREF}/preferencias").status_code == 200
    assert cliente.get(f"{PREF}/preferencias").status_code == 429


@pytest.mark.parametrize(
    ("ruta", "grupo"),
    [
        (f"{URL}/versiones/2/descarte", "acciones"),
        (f"{URL}/versiones/2/adjuntos", "adjuntos"),
    ],
)
def test_sin_permiso_responde_403_aunque_agote_el_maximo(cliente, tabla, ruta, grupo):
    simular_sesion(app, usuario_con_roles("CAJERO"))
    for _ in range(ritmo.POR_MINUTO[grupo] + 1):
        assert cliente.post(ruta).status_code == 403


# REQ asvs 2.3.2
def test_las_altas_se_cuentan_con_el_cliente_ya_bloqueado(ficha, monkeypatch):
    orden: list[str] = []
    monkeypatch.setattr(preferencias, "_bloquear", lambda *_: orden.append("bloqueo"))
    monkeypatch.setattr(
        preferencias.datos,
        "altas_recientes",
        lambda *_: orden.append("conteo") or preferencias.MAX_ALTAS,
    )
    with pytest.raises(HTTPException) as error:
        preferencias.suscribir(
            CONN,
            11,
            tipo="COMERCIAL",
            accion="ALTA",
            medio="OFICINA",
            referencia="Formulario 12",
            por=ID_AUDITORIA,
        )
    assert _codigo(error) == "DEMASIADAS_ALTAS"
    assert orden == ["bloqueo", "conteo"]


# REQ asvs 2.4.1
def test_subir_archivos_tiene_un_maximo_menor(cliente, tabla, almacen):
    """Se rechaza antes de analizar y guardar el archivo."""
    archivo = {"archivo": ("a.pdf", b"", "application/pdf")}
    ruta = f"{URL}/versiones/2/adjuntos"
    for _ in range(ritmo.POR_MINUTO["adjuntos"]):
        assert cliente.post(ruta, files=archivo).status_code == 422
    assert cliente.post(ruta, files=archivo).status_code == 429


# REQ asvs 2.4.1
def test_toda_escritura_y_consulta_de_clientes_cuenta_por_persona():
    """La de suscripciones cuenta dentro: una baja no se frena. Las demás consultas no
    muestran datos de clientes."""
    sin_ritmo = {
        r.name
        for modulo in (
            avisos_router,
            plantillas_router,
            preferencias_router,
            alertas_router,
        )
        for r in cast(Any, modulo.router.routes)
        if not {d.call for d in r.dependant.dependencies}
        & {ritmo.acciones, ritmo.adjuntos, ritmo.consultas}
    }
    assert sin_ritmo == {
        "registrar_suscripcion",
        "obtener_catalogo",
        "listar_plantillas",
        "obtener_plantilla",
        "descargar_adjunto",
        "listar_reglas",
        "contar_pendientes",
        "buscar_responsables",
    }


def test_la_autorizacion_guarda_el_texto_aceptado_y_quien_autoriza(cliente, ficha):
    """K-DAT-18."""
    for cambio, codigo in (
        ({"versionTexto": None}, "VERSION_TEXTO_REQUERIDA"),
        ({"otorgante": None}, "OTORGANTE_REQUERIDO"),
    ):
        respuesta = _suscribir(cliente, "COMERCIAL", "ALTA", **cambio)
        assert (respuesta.status_code, respuesta.json()["code"]) == (422, codigo)
    assert ficha["historial"] == []
    _suscribir(cliente, "COMERCIAL", "ALTA")
    # Al confirmar rige la versión ya aceptada: no se puede indicar otra
    otra = _suscribir(cliente, "COMERCIAL", "CONFIRMACION", versionTexto="v2")
    assert otra.status_code == 400
    historial = _suscribir(cliente, "COMERCIAL", "CONFIRMACION").json()["historial"]
    assert [(h["versionTexto"], h["otorgante"]) for h in historial] == [
        ("Promociones v1", "TITULAR")
    ] * 2
    baja = _suscribir(cliente, "COMERCIAL", "BAJA", None, otorgante="TITULAR")
    assert baja.status_code == 400


@pytest.mark.parametrize(
    ("persona", "otorgante", "vinculo", "resultado"),
    [
        # El lunes 28-dic-2026: 14 años, y 15 cumplidos ese día
        ({"FechaNacimiento": date(2011, 12, 29)}, "TITULAR", 33, "OTORGANTE_NO_VALIDO"),
        ({"FechaNacimiento": date(2011, 12, 29)}, "REPRESENTANTE", 33, 33),
        (
            {"FechaNacimiento": date(2011, 12, 29)},
            "REPRESENTANTE",
            None,
            "REPRESENTANTE_NO_REGISTRADO",
        ),
        ({"FechaNacimiento": date(2011, 12, 28)}, "TITULAR", None, None),
        (
            {"FechaNacimiento": date(2011, 12, 28)},
            "REPRESENTANTE",
            33,
            "OTORGANTE_NO_VALIDO",
        ),
        ({"FechaNacimiento": None}, "TITULAR", None, "FECHA_NACIMIENTO_REQUERIDA"),
        ({"TipoCliente": "Juridico"}, "TITULAR", 44, "OTORGANTE_NO_VALIDO"),
        ({"TipoCliente": "Juridico"}, "REPRESENTANTE", 44, 44),
    ],
)
def test_autoriza_quien_puede_hacerlo(
    cliente, ficha, monkeypatch, persona, otorgante, vinculo, resultado
):
    """K-DAT-20."""
    ficha["persona"].update(persona)
    pedidos = []

    def relacion(_c, _i, tipo, _fecha):
        pedidos.append(tipo)
        return vinculo and {"IdClienteRelacionado": vinculo}

    monkeypatch.setattr(preferencias, "relacion_vigente", relacion)
    respuesta = _suscribir(cliente, "COMERCIAL", "ALTA", otorgante=otorgante)
    if isinstance(resultado, str):
        assert (respuesta.status_code, respuesta.json()["code"]) == (422, resultado)
        assert ficha["historial"] == []
    else:
        assert respuesta.status_code == 201
        assert ficha["historial"][0]["IdRepresentante"] == resultado
    if pedidos:
        juridico = persona.get("TipoCliente") == "Juridico"
        assert pedidos == ["RepresentanteLegal" if juridico else "Tutor"]


def test_una_empresa_con_varios_representantes_se_respalda_en_el_documento(
    cliente, ficha, monkeypatch
):
    ficha["persona"]["TipoCliente"] = "Juridico"
    monkeypatch.setattr(preferencias, "regla_empresarial_vigente", lambda *_: (1, 2))
    respuesta = _suscribir(cliente, "COMERCIAL", "ALTA", otorgante="REPRESENTANTE")
    assert respuesta.status_code == 201
    assert ficha["historial"][0]["IdRepresentante"] is None


def test_un_cliente_de_otra_entidad_no_existe(cliente, ficha):
    otra = PREF.replace("/11", "/22")
    assert cliente.get(f"{otra}/preferencias").status_code == 404
    datos = {"canales": ["SMS"]}
    assert cliente.put(f"{otra}/preferencias", json=datos).status_code == 404
    assert ficha["filas"] == {}


@pytest.mark.parametrize("rol", ["CAJERO", "AUDITOR", "CONTADOR"])
def test_otros_roles_no_ven_las_preferencias(cliente, rol):
    simular_sesion(app, usuario_con_roles(rol))
    assert cliente.get(f"{PREF}/preferencias").status_code == 403


# --- Migraciones -------------------------------------------------------------------


def _sql(ruta: str) -> str:
    return (MIGRACIONES / ruta).read_text(encoding="utf-8")


def test_las_migraciones_aislan_cada_tabla_y_son_reversibles():
    alta = _sql("cooperativa/202612292200_notificaciones_plantillas.up.sql")
    baja = _sql("cooperativa/202612292200_notificaciones_plantillas.down.sql")
    for tabla in (
        "Plantilla",
        "PlantillaVersion",
        "PlantillaAdjunto",
        "EnvioComposicion",
        "EnvioContenido",
        "PreferenciaAviso",
        "Suscripcion",
    ):
        assert f"fn_Filtro(IdEntidad) ON Notificaciones.{tabla}" in alta
        assert f"fn_Bloqueo(IdEntidad) ON Notificaciones.{tabla}" in alta
        assert f"@level1name=N'{tabla}'" in alta
        assert f"DROP TABLE IF EXISTS Notificaciones.{tabla};" in baja
    assert "UNIQUE (IdEntidad, Evento, Canal, Segmento)" in alta
    assert "UNIQUE (IdEntidad, IdPlantilla, Numero)" in alta
    assert "PRIMARY KEY (IdEntidad, IdCliente, Canal)" in alta
    assert "AprobadoPor <> CreadoPor" in alta
    for ruta in MIGRACIONES.glob("*/20261229210*_notificaciones_*.sql"):
        sql = ruta.read_text(encoding="utf-8")
        assert sql.startswith("-- multientidad: una-vez\n")
        assert sql.index("migration_database") < sql.index("BEGIN TRANSACTION")
