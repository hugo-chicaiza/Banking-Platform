"""NOT-I02 · Plantillas aprobadas, preferencias y altas o bajas. Base simulada en memoria;
el SQL se prueba en tests/integration/test_notificaciones_plantillas_sql.py."""

from contextlib import contextmanager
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
from app.main import app
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.notificaciones import adjuntos as carga
from app.modules.notificaciones import (
    plantillas_repository,
    plantillas_router,
    plantillas_service,
    preferencias,
    preferencias_router,
    service,
)
from app.modules.notificaciones.canales import Respuesta, Simulador
from app.modules.notificaciones.modelos import Aviso, ocultar_tarjetas
from app.modules.notificaciones.plantillas import (
    EVENTOS,
    OBLIGATORIAS,
    dinero,
    ejemplo,
    reemplazar,
    revisar,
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
RETIRO = "Se debitó {{monto}}. Si no lo reconoce, {{canal_reporte}}."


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


def test_sin_ningun_canal_no_se_envia():
    filtro = preferencias.filtrar(
        "INFORMATIVO", None, None, cast(Any, _pref(Activo=False)), LUNES
    )
    assert filtro.motivo == "CANALES_DESACTIVADOS"


# --- Reglas del texto --------------------------------------------------------------


@pytest.mark.parametrize(
    ("evento", "cuerpo", "parte"),
    [
        ("PIN_CAMBIADO", "{{saldo}} {{canal_reporte}}", "variables"),
        ("PIN_CAMBIADO", "{{canal_reporte}} {{ 7*7 }}", "variables"),
        ("PIN_CAMBIADO", "{{canal_reporte}} {% x %}", "variables"),
        ("PIN_CAMBIADO", "Entre a coop.fin.ec {{canal_reporte}}", "enlaces"),
        ("PIN_CAMBIADO", "Vea https://x {{canal_reporte}}", "enlaces"),
        ("PIN_CAMBIADO", "4111 1111 1111 1111 {{canal_reporte}}", "tarjeta"),
        ("PIN_CAMBIADO", "Envíenos su contraseña. {{canal_reporte}}", "claves"),
        ("PIN_CAMBIADO", "Confirme el código recibido. {{canal_reporte}}", "claves"),
        ("PIN_CAMBIADO", "Se cambió su clave.", "canal_reporte"),
        ("CUOTA_POR_VENCER", "Su cuota vence.", "baja"),
        ("MOVIMIENTO_DEBITO", "Débito de $20. {{canal_reporte}}", "completas"),
        ("MOVIMIENTO_DEBITO", "Débito por ATM. {{canal_reporte}}", "completas"),
        ("MOVIMIENTO_DEBITO", "Débito cta. ahorros. {{canal_reporte}}", "completas"),
        ("CUOTA_VENCIDA", "Avisaremos a su empleador. {{canal_reporte}}", "amenazar"),
        ("PIN_CAMBIADO", "a" * 451 + "{{canal_reporte}}", "SMS"),
    ],
)
def test_no_se_guarda_un_texto_que_incumple(evento, cuerpo, parte):
    faltas = revisar(EVENTOS[evento], "SMS", "Aviso", cuerpo)
    assert len(faltas) == 1 and parte in faltas[0]


@pytest.mark.parametrize(
    ("evento", "cuerpo"),
    [
        ("MOVIMIENTO_DEBITO", RETIRO),
        ("PIN_CAMBIADO", "No comparta su clave con nadie. {{canal_reporte}}"),
        ("PIN_CAMBIADO", "Nunca le pediremos su contraseña. {{canal_reporte}}"),
        ("PIN_CAMBIADO", "Se cambió la clave de su tarjeta. {{canal_reporte}}"),
        ("CUOTA_VENCIDA", "Podemos iniciar acciones legales. {{canal_reporte}}"),
        ("CUOTA_POR_VENCER", CUOTA),
        ("DOCUMENTO_VENCIDO", "Escriba a ayuda@coop.fin.ec. {{baja}}"),
    ],
)
def test_un_texto_correcto_se_acepta(evento, cuerpo):
    assert revisar(EVENTOS[evento], "SMS", "Aviso", cuerpo) == []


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

    def version(self, _conn, id_, *, bloquear=False):
        return dict(self.filas[id_]) if id_ in self.filas else None

    def versiones(self, _conn, id_plantilla):
        filas = [f for f in self.filas.values() if f["IdPlantilla"] == id_plantilla]
        return [
            f | {"Vigente": f["Estado"] == "Aprobada" and f["FinUtc"] is None}
            for f in sorted(filas, key=lambda f: -f["Numero"])
        ]

    def listar(self, conn):
        return self.versiones(conn, 5)

    def actualizar_version(self, _conn, id_, valores):
        self.filas[id_].update(valores)

    def cerrar_vigencias(self, _conn, _id, excepto, inicio):
        for f in self.filas.values():
            if f["IdVersion"] != excepto and f["Estado"] == "Aprobada":
                f["FinUtc"] = max(f["InicioUtc"], inicio)

    def adjuntos(self, _conn, ids):
        return [a for a in self.archivos if a["IdVersion"] in ids]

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


def test_la_operacion_coincide_con_su_migracion():
    operacion = registro_inicial().obtener("NOT-PLANTILLA", "PlantillaAviso")
    sql = _sql("seguridad/202612291601_notificaciones_plantillas.up.sql")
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


@pytest.mark.parametrize("rol", ["CAJERO", "ASESOR", "AUDITOR"])
def test_solo_administracion_edita_plantillas(cliente, rol):
    simular_sesion(app, usuario_con_roles(rol))
    assert cliente.post(f"{URL}/versiones/2/descarte").status_code == 403


# --- Adjuntos ----------------------------------------------------------------------

PDF = {"archivo": ("tarifas.pdf", b"%PDF-1.4 prueba", "application/pdf")}


class Almacen:
    def __init__(self) -> None:
        self.guardados: dict[str, bytes] = {}

    def guardar(self, contenido, *, origen, tipos):
        assert tipos == ("application/pdf",)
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
    return almacen


def test_subir_descargar_y_quitar_un_adjunto(cliente, tabla, almacen):
    ruta = f"{URL}/versiones/2/adjuntos"
    subida = cliente.post(ruta, files=PDF)
    assert subida.status_code == 201
    adjunto = subida.json()["versiones"][0]["adjuntos"][0]
    assert adjunto["nombre"] == "tarifas.pdf" and "clave" not in adjunto
    descarga = cliente.get(f"{ruta}/1/contenido")
    assert descarga.content == b"%PDF-1.4 prueba"
    assert descarga.headers["content-disposition"].startswith("attachment")
    assert cliente.get(f"{ruta}/9/contenido").status_code == 404
    assert cliente.delete(f"{ruta}/1").json()["versiones"][0]["adjuntos"] == []
    assert almacen.guardados == {}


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
    }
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

    def registrar(_c, _i, *, tipo, accion, medio, referencia, por):
        estado["historial"].insert(
            0,
            {
                "TipoEnvio": tipo,
                "Accion": accion,
                "Medio": medio,
                "Referencia": referencia,
                "RegistradoUtc": LUNES,
            },
        )

    monkeypatch.setattr(datos, "ultima_accion", ultima)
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
    ],
)
def test_unas_preferencias_invalidas_no_se_guardan(cliente, ficha, cambios):
    datos = {"canales": ["SMS"]} | cambios
    assert cliente.put(f"{PREF}/preferencias", json=datos).status_code == 400
    assert ficha["filas"] == {}


def _suscribir(cliente, tipo, accion, referencia: str | None = "Formulario 12"):
    datos = {"tipo": tipo, "accion": accion, "medio": "OFICINA"}
    if referencia:
        datos["referencia"] = referencia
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
    alta = _sql("cooperativa/202612291600_notificaciones_plantillas.up.sql")
    baja = _sql("cooperativa/202612291600_notificaciones_plantillas.down.sql")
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
    for ruta in MIGRACIONES.glob("*/20261229160*_notificaciones_*.sql"):
        sql = ruta.read_text(encoding="utf-8")
        assert sql.startswith("-- multientidad: una-vez\n")
        assert sql.index("migration_database") < sql.index("BEGIN TRANSACTION")
