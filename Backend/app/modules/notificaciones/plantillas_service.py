"""Plantillas con aprobación de otra persona y composición de cada aviso (NOT-I02)."""

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, column, select, table
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.documentos import ErrorDocumento, obtener_servicio, problema_documento
from app.core.documentos.clamav import AnalisisNoDisponible, analizar_clamav
from app.core.trazabilidad import en_traza_vigente
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.notificaciones import plantillas_repository as datos
from app.modules.notificaciones.adjuntos import (
    DIAS_CUOTA,
    MAX_ADJUNTOS,
    MAX_POR_PERSONA,
    ORIGEN,
    Archivo,
)
from app.modules.notificaciones.canales import CANALES
from app.modules.notificaciones.modelos import DESFASE, Aviso, Canal
from app.modules.notificaciones.plantillas import (
    EVENTOS,
    FALLOS,
    MAX_SMS,
    OBLIGATORIAS,
    SEGMENTOS,
    Contenido,
    Contexto,
    Evento,
    componer,
    ejemplo,
    elegir,
    revisar,
    valores,
)
from app.modules.notificaciones.preferencias import es_juridico, nombre_de
from app.modules.organizacion import repository as organizacion

CODIGO = "NOT-PLANTILLA"
TIPO = "PlantillaAviso"
ROLES = ("ADMIN", "SUPERVISOR")
_ABIERTAS = ("Borrador", "EnAprobacion")
# Cuántas versiones se leen de una vez
_PAGINA = 20

_USUARIO = table(
    "Usuarios",
    column("UsuarioID"),
    column("Nombres"),
    column("Apellidos"),
    schema="Organizacion",
)


# --- Composición -------------------------------------------------------------------


def componer_aviso(
    conn: Connection, id_envio: int, aviso: Aviso, institucion: str
) -> None:
    """Guarda el texto de cada canal con plantilla vigente, o por qué no se usó una.

    Nunca impide el aviso: sin plantilla aprobada sale el texto del sistema. Solo lo
    comercial exige plantilla, y eso lo decide el despacho.
    """
    contenidos: dict[Canal, Contenido] = {}
    motivo: str | None = None
    evento = EVENTOS.get(aviso.evento)
    if aviso.id_cliente is not None and evento is not None:
        motivo = "PLANTILLA_DE_OTRA_CATEGORIA"
        if evento.categoria == aviso.categoria:
            contenidos, motivo = _componer(conn, aviso, institucion)
    with en_traza_vigente() as traza:
        datos.guardar_composicion(
            conn, id_envio, aviso.monto, motivo, contenidos, traza[:64]
        )


def _componer(
    conn: Connection, aviso: Aviso, institucion: str
) -> tuple[dict[Canal, Contenido], str | None]:
    persona = datos.persona(conn, aviso.id_cliente or 0)
    if persona is None:
        return {}, "DATOS_INCOMPLETOS"
    segmento = "JURIDICO" if es_juridico(persona) else "NATURAL"
    filas, sin_aprobar = datos.utilizables(conn, aviso.evento, segmento)
    if not filas:
        return {}, "PLANTILLA_SIN_APROBAR" if sin_aprobar else "SIN_PLANTILLA"
    entidad = organizacion.obtener_entidad(conn) or {}
    variables = valores(
        aviso,
        Contexto(
            nombre_de(persona),
            institucion,
            (entidad.get("telefono") or "").strip() or None,
        ),
    )
    contenidos: dict[Canal, Contenido] = {}
    fallos: set[str] = set()
    for canal, f in elegir(filas, segmento).items():
        compuesto = componer(
            int(str(f["IdVersion"])),
            canal,
            str(f["Asunto"]),
            str(f["Cuerpo"]),
            variables,
        )
        if isinstance(compuesto, Contenido):
            contenidos[canal] = compuesto
        else:
            fallos.add(compuesto)
    if fallos:
        # Se guarda un solo motivo por aviso: primero el que afecta a cualquier canal
        return contenidos, min(fallos, key=FALLOS.index)
    if len(contenidos) < len(CANALES):
        return contenidos, "PLANTILLA_SIN_APROBAR" if sin_aprobar else "SIN_PLANTILLA"
    return contenidos, None


def numero_version(conn: Connection, id_version: int) -> int:
    fila = datos.version(conn, id_version)
    return int(fila["Numero"]) if fila else 0


# --- Consulta ----------------------------------------------------------------------


def catalogo() -> dict[str, Any]:
    return {
        "eventos": [
            {
                "codigo": e.codigo,
                "nombre": e.nombre,
                "categoria": e.categoria,
                "obligatorio": e.categoria in OBLIGATORIAS,
                "variables": [
                    {"nombre": n, "descripcion": d, "ejemplo": x}
                    for n, (d, x) in e.variables.items()
                ],
            }
            for e in EVENTOS.values()
        ],
        "canales": list(CANALES),
        "tipos_cliente": list(SEGMENTOS),
        "max_sms": MAX_SMS,
        "max_adjuntos": MAX_ADJUNTOS,
    }


def _nombres(ids: Iterable[int | None]) -> dict[int, str]:
    """Los nombres viven en SeguridadDB. Si no responde, se muestra el número."""
    buscados = sorted({i for i in ids if i is not None})
    if not buscados:
        return {}
    u = _USUARIO.c
    try:
        with get_engine("seguridad").connect() as conn:
            filas = conn.execute(
                select(u.UsuarioID, u.Nombres, u.Apellidos).where(
                    u.UsuarioID.in_(buscados)
                )
            ).all()
    except SQLAlchemyError:
        return {}
    return {
        f.UsuarioID: f"{f.Nombres or ''} {f.Apellidos or ''}".strip() for f in filas
    }


def _utc(valor: datetime | None) -> datetime | None:
    return None if valor is None else valor.replace(tzinfo=UTC)


def _resumen(filas: list[dict[str, Any]]) -> dict[str, Any]:
    """`filas`: las versiones de una misma combinación, la más reciente primero."""
    vigente = next((f for f in filas if f["Vigente"]), None)
    abierta = next((f for f in filas if f["Estado"] in _ABIERTAS), None)
    return {
        "id_plantilla": filas[0]["IdPlantilla"],
        "evento": filas[0]["Evento"],
        "canal": filas[0]["Canal"],
        "tipo_cliente": filas[0]["Segmento"],
        "version_vigente": vigente["Numero"] if vigente else None,
        "version_abierta": abierta["Numero"] if abierta else None,
        "estado_abierta": abierta["Estado"] if abierta else None,
    }


def listar(conn: Connection) -> list[dict[str, Any]]:
    grupos: dict[int, list[dict[str, Any]]] = {}
    for fila in datos.actuales(conn):
        grupos.setdefault(fila["IdPlantilla"], []).append(fila)
    return [_resumen(g) for g in grupos.values()]


def obtener(
    conn: Connection, id_plantilla: int, id_usuario: int, antes_de: int | None = None
) -> dict[str, Any]:
    """Una página de versiones. La primera incluye siempre la vigente, aunque sea más
    antigua; la abierta es la última que se creó, así que ya está en ella."""
    actuales = datos.actuales(conn, id_plantilla)
    if not actuales:
        raise problema(404, "PLANTILLA_NO_ENCONTRADA", "La plantilla no existe.")
    filas = datos.versiones(conn, id_plantilla, _PAGINA + 1, antes_de)
    siguiente = None
    if len(filas) > _PAGINA:
        filas = filas[:_PAGINA]
        siguiente = filas[-1]["Numero"]
    if antes_de is None:
        leidas = {f["IdVersion"] for f in filas}
        filas += [f for f in actuales if f["Vigente"] and f["IdVersion"] not in leidas]
    nombres = _nombres(f[k] for f in filas for k in ("CreadoPor", "AprobadoPor"))
    adjuntos: dict[int, list[dict[str, Any]]] = {}
    for a in datos.adjuntos(conn, [f["IdVersion"] for f in filas]):
        adjuntos.setdefault(a["IdVersion"], []).append(
            {
                "id_adjunto": a["IdAdjunto"],
                "nombre": a["Nombre"],
                "tamano": a["Tamano"],
            }
        )

    def quien(id_: int | None) -> str | None:
        return None if id_ is None else nombres.get(id_) or f"Usuario {id_}"

    return _resumen(actuales) | {
        "antes_de": siguiente,
        "versiones": [
            {
                "id_version": f["IdVersion"],
                "id_plantilla": f["IdPlantilla"],
                "numero": f["Numero"],
                "estado": f["Estado"],
                "vigente": bool(f["Vigente"]),
                "asunto": f["Asunto"],
                "cuerpo": f["Cuerpo"],
                "vigencia_desde": f["VigenciaDesde"],
                "vigencia_hasta": f["VigenciaHasta"],
                "inicio_utc": _utc(f["InicioUtc"]),
                "fin_utc": _utc(f["FinUtc"]),
                "motivo_rechazo": f["MotivoRechazo"],
                "creado_por": quien(f["CreadoPor"]),
                "creado_utc": _utc(f["CreadoUtc"]),
                "aprobado_por": quien(f["AprobadoPor"]),
                "aprobado_utc": _utc(f["AprobadoUtc"]),
                "es_propia": f["CreadoPor"] == id_usuario,
                "adjuntos": adjuntos.get(f["IdVersion"], []),
            }
            for f in filas
        ],
    }


def _evento(codigo: str) -> Evento:
    evento = EVENTOS.get(codigo)
    if evento is None:
        raise problema(422, "EVENTO_NO_VALIDO", "El evento no existe.")
    return evento


def vista_previa(codigo: str, canal: Canal, asunto: str, cuerpo: str) -> dict[str, Any]:
    evento = _evento(codigo)
    titulo, texto = ejemplo(evento, asunto, cuerpo)
    return {
        "asunto": titulo,
        "cuerpo": texto,
        "observaciones": revisar(evento, canal, asunto, cuerpo),
    }


# --- Edición -----------------------------------------------------------------------


def _exigir_valida(codigo: str, canal: Canal, asunto: str, cuerpo: str) -> None:
    faltas = revisar(_evento(codigo), canal, asunto, cuerpo)
    if faltas:
        raise problema(422, "PLANTILLA_NO_VALIDA", " ".join(faltas))


def _exigir_fecha(hasta: date | None) -> None:
    # Rige hasta el final de ese día: el último que admite el calendario no tiene siguiente
    if hasta == date.max:
        raise problema(
            422,
            "FECHA_FUERA_DE_RANGO",
            "La vigencia no puede terminar el 31/12/9999. Déjela sin fecha final.",
        )


def _exigir_vigencia(hasta: date | None, hoy: date) -> None:
    _exigir_fecha(hasta)
    if hasta is not None and hasta < hoy:
        raise problema(422, "VIGENCIA_VENCIDA", "La vigencia ya terminó.")


def _version(conn: Connection, id_version: int) -> dict[str, Any]:
    fila = datos.version(conn, id_version, bloquear=True)
    if fila is None:
        raise problema(404, "VERSION_NO_ENCONTRADA", "La versión no existe.")
    return fila


def version_de(conn: Connection, id_version: int) -> dict[str, Any]:
    fila = datos.version(conn, id_version)
    if fila is None:
        raise problema(404, "VERSION_NO_ENCONTRADA", "La versión no existe.")
    return fila


def exigir_propia(
    fila: Mapping[str, Any], id_usuario: int, estados: tuple[str, ...] = ("Borrador",)
) -> None:
    if fila["CreadoPor"] != id_usuario:
        raise problema(
            403,
            "BORRADOR_AJENO",
            "Solo quien creó el borrador puede cambiarlo o enviarlo a aprobar.",
        )
    if fila["Estado"] not in estados:
        raise problema(409, "VERSION_NO_EDITABLE", "La versión ya no es un borrador.")


def crear(
    conn: Connection,
    *,
    evento: str,
    canal: Canal,
    segmento: str,
    contenido: Mapping[str, Any],
    por: int,
    hoy: date,
) -> tuple[int, int]:
    """Un borrador nuevo de la combinación. Devuelve los ids de plantilla y versión."""
    _exigir_valida(evento, canal, contenido["Asunto"], contenido["Cuerpo"])
    _exigir_vigencia(contenido["VigenciaHasta"], hoy)
    try:
        id_plantilla = datos.plantilla(conn, evento, canal, segmento)
        numero, abierta = datos.ultimo_numero(conn, id_plantilla)
        if not abierta:
            nueva = {**contenido, "CreadoPor": por}
            return id_plantilla, datos.insertar_version(
                conn, id_plantilla, numero + 1, nueva
            )
    except IntegrityError:
        pass  # otra persona lo creó a la vez
    raise problema(
        409,
        "BORRADOR_EXISTENTE",
        "Ya hay una versión en preparación para ese evento, canal y tipo de cliente.",
    )


def editar(
    conn: Connection,
    id_version: int,
    contenido: Mapping[str, Any],
    por: int,
    hoy: date,
) -> dict[str, Any]:
    fila = _version(conn, id_version)
    exigir_propia(fila, por)
    _exigir_valida(
        fila["Evento"], fila["Canal"], contenido["Asunto"], contenido["Cuerpo"]
    )
    _exigir_vigencia(contenido["VigenciaHasta"], hoy)
    datos.actualizar_version(conn, id_version, contenido)
    return fila


def descartar(conn: Connection, id_version: int) -> dict[str, Any]:
    """También en aprobación: la solicitud pendiente ya no se puede aplicar."""
    fila = _version(conn, id_version)
    if fila["Estado"] not in _ABIERTAS:
        raise problema(409, "VERSION_NO_EDITABLE", "La versión ya no es un borrador.")
    datos.actualizar_version(conn, id_version, {"Estado": "Descartada"})
    return fila


def exigir_enviable(conn: Connection, id_version: int, por: int) -> None:
    # EnAprobacion también: si el sistema canceló la solicitud, se envía de nuevo. Con
    # una en curso, la cola responde 409.
    exigir_propia(_version(conn, id_version), por, _ABIERTAS)


# --- Adjuntos ----------------------------------------------------------------------


def exigir_adjuntable(conn: Connection, id_version: int, por: int) -> None:
    fila = _version(conn, id_version)
    exigir_propia(fila, por)
    if fila["Canal"] != "CORREO":
        raise problema(
            422, "CANAL_SIN_ADJUNTOS", "Solo el correo admite archivos adjuntos."
        )
    if len(datos.adjuntos(conn, [id_version])) >= MAX_ADJUNTOS:
        raise problema(
            409, "LIMITE_ADJUNTOS", f"Se admiten hasta {MAX_ADJUNTOS} archivos."
        )
    if not datos.reservar_cuota(conn, por):
        raise problema(
            409, "CARGA_EN_CURSO", "Tiene otra carga en curso. Intente de nuevo."
        )
    if datos.adjuntos_recientes(conn, por, DIAS_CUOTA) >= MAX_POR_PERSONA:
        raise problema(
            409,
            "CUOTA_ADJUNTOS",
            f"Ya subió {MAX_POR_PERSONA} archivos en los últimos {DIAS_CUOTA} días. "
            "Quite uno de un borrador o intente más tarde.",
        )


def almacenar(archivo: Archivo) -> Any:
    """Analiza, cifra y guarda el PDF. Fuera de toda transacción de la base."""
    try:
        return obtener_servicio().guardar(
            archivo.contenido,
            origen=ORIGEN,
            tipos=("application/pdf",),
            analisis_adicional=analizar_clamav,
        )
    except AnalisisNoDisponible:
        raise problema(
            503,
            "ANALISIS_NO_DISPONIBLE",
            "No se pudo analizar el archivo. Inténtelo más tarde.",
        ) from None
    except ErrorDocumento as exc:
        raise problema_documento(exc) from None


def adjuntar(
    conn: Connection, id_version: int, nombre: str, referencia: Any, por: int
) -> int:
    exigir_adjuntable(conn, id_version, por)
    try:
        return datos.insertar_adjunto(
            conn,
            id_version,
            nombre=nombre,
            clave=referencia.clave,
            sha256=referencia.sha256,
            tamano=referencia.tamano,
        )
    except IntegrityError:
        raise problema(
            409, "ADJUNTO_REPETIDO", "Ese archivo ya está adjunto."
        ) from None


def _adjunto(conn: Connection, id_version: int, id_adjunto: int) -> dict[str, Any]:
    for fila in datos.adjuntos(conn, [id_version]):
        if fila["IdAdjunto"] == id_adjunto:
            return fila
    raise problema(404, "ADJUNTO_NO_ENCONTRADO", "El archivo no existe.")


def quitar_adjunto(conn: Connection, id_version: int, id_adjunto: int, por: int) -> str:
    """Devuelve la clave del documento, para borrarlo después de confirmar."""
    exigir_propia(_version(conn, id_version), por)
    fila = _adjunto(conn, id_version, id_adjunto)
    datos.quitar_adjunto(conn, id_adjunto)
    return str(fila["Clave"])


def leer_adjunto(conn: Connection, id_version: int, id_adjunto: int) -> tuple[Any, str]:
    fila = _adjunto(conn, id_version, id_adjunto)
    try:
        return obtener_servicio().leer(fila["Clave"]), fila["Nombre"]
    except ErrorDocumento as exc:
        raise problema_documento(exc) from None


# --- Aprobación (cola E0-08) -------------------------------------------------------


def _publica(fila: Mapping[str, Any], nombres: list[str]) -> dict[str, Any]:
    """Lo que ve quien aprueba."""
    desde, hasta = fila["VigenciaDesde"], fila["VigenciaHasta"]
    return {
        "evento": fila["Evento"],
        "canal": fila["Canal"],
        "tipoCliente": fila["Segmento"],
        "version": fila["Numero"],
        "asunto": fila["Asunto"],
        "cuerpo": fila["Cuerpo"],
        "adjuntos": nombres,
        "vigenciaDesde": desde.isoformat() if desde else None,
        "vigenciaHasta": hasta.isoformat() if hasta else None,
    }


class AprobacionPlantilla:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        id_version = int(objetivo.id)
        fila = _version(conn, id_version)
        if fila["Estado"] not in _ABIERTAS:
            raise problema(
                409, "VERSION_NO_EDITABLE", "La versión ya no es un borrador."
            )
        _exigir_valida(fila["Evento"], fila["Canal"], fila["Asunto"], fila["Cuerpo"])
        _exigir_vigencia(fila["VigenciaHasta"], hoy)
        vigente = next(
            (v for v in datos.actuales(conn, fila["IdPlantilla"]) if v["Vigente"]),
            None,
        )
        antes = (
            _publica(vigente, self._nombres(conn, vigente["IdVersion"]))
            if vigente
            else {}
        )
        despues = _publica(fila, self._nombres(conn, id_version))
        version = self.version(conn, objetivo)
        datos.actualizar_version(
            conn, id_version, {"Estado": "EnAprobacion", "MotivoRechazo": None}
        )
        return Plan({"idVersion": id_version}, antes, despues, version)

    @staticmethod
    def _nombres(conn: Connection, id_version: int) -> list[str]:
        return [a["Nombre"] for a in datos.adjuntos(conn, [id_version])]

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        """Huella de lo que se aprueba: si algo cambió, la solicitud no se aplica."""
        fila = _version(conn, int(objetivo.id))
        adjuntos = datos.adjuntos(conn, [fila["IdVersion"]])
        partes = [
            fila["Estado"] in _ABIERTAS,
            fila["IdPlantilla"],
            fila["Numero"],
            fila["CreadoPor"],
            fila["Asunto"],
            fila["Cuerpo"],
            str(fila["VigenciaDesde"]),
            str(fila["VigenciaHasta"]),
            [(a["Nombre"], a["Sha256"]) for a in adjuntos],
        ]
        return hashlib.sha256(json.dumps(partes).encode()).hexdigest()

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("La plantilla requiere a la persona que la aprueba.")


def aprobar(conn: Connection, objetivo: Objetivo, id_aprobador: int) -> None:
    """Empieza a regir ahora o en su fecha, y cierra la versión anterior."""
    id_version = int(objetivo.id)
    fila = _version(conn, id_version)
    _exigir_segunda_persona(fila, id_aprobador)
    if fila["Estado"] != "EnAprobacion":
        raise problema(
            409, "VERSION_NO_EDITABLE", "La versión ya no espera aprobación."
        )
    ahora = datos.ahora(conn)
    desde, hasta = fila["VigenciaDesde"], fila["VigenciaHasta"]
    _exigir_fecha(hasta)
    inicio = max(ahora, datos.en_utc(desde, DESFASE)) if desde else ahora
    # La vigencia incluye el último día completo, en hora de Ecuador
    fin = datos.en_utc(hasta + timedelta(days=1), DESFASE) if hasta else None
    if fin is not None and fin <= inicio:
        raise problema(409, "VIGENCIA_VENCIDA", "La vigencia ya terminó; rechácela.")
    datos.cerrar_vigencias(conn, fila["IdPlantilla"], id_version, inicio)
    datos.actualizar_version(
        conn,
        id_version,
        {
            "Estado": "Aprobada",
            "AprobadoPor": id_aprobador,
            "AprobadoUtc": ahora,
            "InicioUtc": inicio,
            "FinUtc": fin,
        },
    )


def _exigir_segunda_persona(fila: Mapping[str, Any], id_aprobador: int) -> None:
    if fila["CreadoPor"] == id_aprobador:
        raise problema(
            403,
            "APROBADOR_ES_AUTOR",
            "Otra persona debe aprobar la plantilla que usted escribió.",
        )


def validar_aprobador(objetivo: Objetivo, id_aprobador: int) -> None:
    """Se comprueba antes de registrar la decisión, también por encargo (ASVS 2.3.5)."""
    with get_engine("cooperativa").connect() as conn:
        fila = datos.version(conn, int(objetivo.id))
    if fila is None:
        raise problema(404, "VERSION_NO_ENCONTRADA", "La versión no existe.")
    _exigir_segunda_persona(fila, id_aprobador)


def devolver(conn: Connection, fila: dict[str, Any]) -> None:
    """Rechazada o cancelada: vuelve a ser un borrador, con el motivo a la vista."""
    version = _version(conn, int(fila["IdObjetivo"]))
    if version["Estado"] != "EnAprobacion":
        return
    motivo = fila["Comentario"] if fila["Estado"] == "Rechazada" else None
    datos.actualizar_version(
        conn, version["IdVersion"], {"Estado": "Borrador", "MotivoRechazo": motivo}
    )


OPERACION = Operacion(
    CODIGO,
    TIPO,
    "cooperativa",
    frozenset(ROLES),
    "notificaciones:aprobar",
    AprobacionPlantilla(),
    tabla_auditada="Notificaciones.PlantillaVersion",
    evento_ejecucion="NOT_PLANTILLA_APROBADA",
    solicitud_directa=False,
    aplicar_con_aprobador=aprobar,
    validar_aprobador=validar_aprobador,
    aplicar_descarte=devolver,
    roles_aprobacion=frozenset(ROLES),
)
