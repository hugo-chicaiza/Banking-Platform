"""Envío de avisos por canales (NOT-I01).

El módulo que origina el aviso llama a `encolar` dentro de su transacción: si la operación
se confirma, el aviso queda guardado; si se revierte, no existe (transactional outbox).
Después de confirmar, `despachar` lo envía en el acto y la tarea NOT_DESPACHAR recoge lo
que quede. Un fallo de envío nunca toca la operación, que ya terminó.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as hora
from functools import partial
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database import tras_confirmar
from app.core.database.db import get_engine
from app.core.database.entidad import Entidad, en_entidad
from app.core.documentos import ErrorDocumento, obtener_servicio
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import en_traza, log_evento
from app.modules.clientes.visibilidad import enmascarar_email, enmascarar_telefono
from app.modules.notificaciones import (
    plantillas_repository,
    plantillas_service,
    preferencias,
    repository,
)
from app.modules.notificaciones.canales import (
    CANALES,
    Adjunto,
    Conector,
    Mensaje,
    Respuesta,
    Simulador,
    enviar,
)
from app.modules.notificaciones.modelos import (
    DESFASE,
    ORDEN_SOCIO,
    ORDEN_USUARIO,
    Aviso,
    Canal,
    Paso,
    en_una_linea,
    siguiente_paso,
)
from app.modules.notificaciones.plantillas import texto_del_sistema
from app.modules.notificaciones.schemas import (
    AplazamientoItem,
    ContenidoCanal,
    EnvioDetalle,
    EnvioItem,
    FiltrosEnvios,
    IntentoItem,
    PageEnvios,
)
from app.modules.parametros import feriados, general

logger = logging.getLogger(__name__)

# Cobranza: de 07h00 a 20h00 en días hábiles (LODC, art. 49)
_ABRE, _CIERRA = hora(7), hora(20)

_RESERVA_S = 120
# La tarea comparte el ciclo de 60 s del planificador con las demás
_PRESUPUESTO_S = 20.0
_REINTENTOS = 3


@dataclass(frozen=True)
class Contacto:
    destino: str
    enmascarado: str


def encolar(conn: Connection, aviso: Aviso) -> int:
    """Guarda el aviso en la transacción de quien llama, sin commit. Devuelve su id.

    Si el evento tiene plantillas aprobadas, guarda el texto de cada canal ya compuesto: lo
    que cambie después en la plantilla no altera este aviso. Si no, sale el texto del aviso.
    Con la misma clave devuelve el envío que ya existe; si el contenido cambió, 409.
    """
    previo = repository.previo(conn, aviso.clave)
    if previo is not None:
        id_envio, huella = previo
        if huella != aviso.huella:
            raise problema(
                409, "AVISO_INCOMPATIBLE", "El aviso ya existe con otro contenido."
            )
        return id_envio
    return encolar_nuevo(conn, aviso)


def remitente(conn: Connection) -> str:
    """Nombre de la cooperativa. Un error SQL sale siempre: pudo revertir la transacción
    (p. ej. un interbloqueo) y el aviso anunciaría algo que no ocurrió."""
    # Evita el ciclo con organizacion
    from app.modules.organizacion import repository as organizacion
    from app.modules.organizacion.service import resolver_presentacion

    perfil = organizacion.obtener_entidad(conn)
    nombre = resolver_presentacion(perfil, get_settings()).nombre
    return en_una_linea(nombre or "Sistema de gestión")[:150]


def encolar_nuevo(conn: Connection, aviso: Aviso, firma: str | None = None) -> int:
    """`encolar` para una clave que nace en esta transacción: inserta sin buscarla antes,
    así no toma bloqueos de rango que pondrían en fila a las demás operaciones. Una clave
    repetida la rechaza la restricción única."""
    firma = firma or remitente(conn)
    id_envio = repository.insertar(conn, aviso, firma, texto_del_sistema(aviso))
    plantillas_service.componer_aviso(conn, id_envio, aviso, firma)
    return id_envio


def vincular_contacto_anterior(
    conn: Connection, id_envio: int, id_historial: int
) -> None:
    """El aviso irá solo al contacto que ese cambio reemplazó, no al vigente."""
    repository.vincular_contacto_anterior(conn, id_envio, id_historial)


def contactos_anteriores(campo: str, valor: str | None) -> dict[Canal, Contacto]:
    """Los destinos que da el valor reemplazado de un campo de contacto del cliente."""
    valor = (valor or "").strip()
    if campo.upper() == "EMAIL":
        if not valor or valor.endswith("@anonimizado.invalid"):
            return {}
        return {"CORREO": _correo(valor)}
    if campo.upper() == "TELEFONOCELULAR" and valor and set(valor) != {"0"}:
        movil = _movil(valor)
        return {"SMS": movil, "WHATSAPP": movil}
    return {}


# --- Despacho ----------------------------------------------------------------------


def despachar(entidad: Entidad, id_envio: int) -> None:
    """Envía un aviso recién confirmado sin esperar a la tarea. Nunca lanza.

    Recibe la entidad porque corre después de la petición, cuando ya no hay sesión.
    """
    try:
        with en_entidad(entidad):
            _despachar(id_envio)
    except Exception as exc:  # noqa: BLE001 - la tarea lo reintenta
        logger.error("notificaciones: despacho diferido tipo=%s", type(exc).__name__)


def programar_despacho(conn: Connection, entidad: Entidad) -> None:
    """Al devolver la conexión se envía lo pendiente de la entidad."""
    tras_confirmar.programar(
        conn, ("avisos", entidad.id), partial(despachar_pendientes, entidad)
    )


def despachar_pendientes(entidad: Entidad) -> None:
    """Envía juntos los avisos pendientes: mientras uno espera su reintento avanzan los
    demás, así un canal caído no detiene la cola. Los que esperan más de una pasada
    (rondas, horario de cobranza) quedan para la tarea o la siguiente operación."""
    with en_entidad(entidad):
        _despachar()
        with get_engine("cooperativa").connect() as conn:
            falta = repository.milisegundos_para_el_proximo(conn)
    if falta is not None and falta <= _PRESUPUESTO_S * 1000:
        tras_confirmar.entregar(
            ("avisos", entidad.id), partial(despachar_pendientes, entidad)
        )


def ejecutar() -> Conteo:
    """Tarea NOT_DESPACHAR: los avisos pendientes de la entidad en curso."""
    return _despachar()


def _despachar(
    id_envio: int | None = None,
    *,
    dormir: Callable[[float], None] = time.sleep,
    reloj: Callable[[], float] = time.monotonic,
) -> Conteo:
    """Un paso por envío y vuelta: mientras uno espera su reintento avanzan los demás."""
    conteo = Conteo()
    limite = reloj() + _PRESUPUESTO_S
    while reloj() < limite:
        token, falta, traza = str(uuid4()), None, None
        with get_engine("cooperativa").begin() as conn:
            envio = repository.tomar(conn, token, _RESERVA_S, id_envio)
            if envio is not None:
                # Lo abierto es de un proceso que murió: no se sabe si llegó
                repository.cerrar_huerfanos(conn, envio["IdEnvio"])
                traza = plantillas_repository.traza(conn, envio["IdEnvio"])
            else:
                falta = repository.milisegundos_para_el_proximo(conn, id_envio)
        if envio is None:
            if falta is None or reloj() + falta / 1000 >= limite:
                break
            dormir(max(falta / 1000, 0.05))
            continue
        conteo.procesados += 1
        # La traza de la operación que lo originó, también en los reintentos de la tarea
        with en_traza(traza):
            try:
                if _avanzar(envio, token):
                    conteo.modificados += 1
            except (SQLAlchemyError, HTTPException) as exc:
                # La reserva vence y se reintenta; los demás avisos siguen
                conteo.errores += 1
                logger.error(
                    "notificaciones: envio=%s sin avanzar tipo=%s",
                    envio["IdEnvio"],
                    type(exc).__name__,
                )
    return conteo


def _avanzar(envio: Mapping[str, Any], token: str) -> bool:
    """Un paso del envío. True si terminó. Ninguna transacción abarca un conector."""
    id_envio = int(envio["IdEnvio"])
    motor = get_engine("cooperativa")
    with motor.begin() as conn:
        monto, _, contenidos = plantillas_repository.leer_composicion(conn, id_envio)
        envio = {**envio, "Monto": monto, "Contenidos": contenidos}
        paso, contactos = _decidir(conn, envio, envio["Ahora"])
        conectores = _conectores(conn, envio["Ahora"]) if paso.canales else {}
    for canal in paso.canales:
        contacto, conector = contactos[canal], conectores[canal]
        with motor.begin() as conn:
            # Antes que el envío: dos cobros al mismo cliente esperan sin bloquearse entre sí
            if not _cobranza_permitida(conn, envio, canal):
                continue
            # Una baja recién registrada vale desde ya, no desde el próximo aviso
            if canal not in _filtro(conn, envio, repository.ahora(conn)).canales:
                continue
            if not repository.renovar(conn, id_envio, token, _RESERVA_S):
                return False  # otro proceso tomó el envío
            id_intento = repository.abrir_intento(
                conn, id_envio, canal, conector.proveedor, contacto.enmascarado
            )
            contenido = contenidos.get(canal)
            referencias = (
                plantillas_repository.adjuntos(conn, [contenido.id_version])
                if contenido is not None and canal == "CORREO"
                else []
            )
        adjuntos = _adjuntos(referencias)
        respuesta = (
            Respuesta(False, "ADJUNTO_NO_DISPONIBLE")
            if adjuntos is None
            else enviar(
                conector,
                Mensaje(
                    clave=f"{id_envio}:{canal}",
                    destino=contacto.destino,
                    remitente=envio["Remitente"],
                    asunto=contenido.asunto if contenido else envio["Asunto"],
                    texto=contenido.texto if contenido else envio["Texto"],
                    adjuntos=adjuntos,
                ),
            )
        )
        with motor.begin() as conn:
            repository.cerrar_intento(
                conn, id_intento, respuesta.entregado, respuesta.detalle
            )
        if not respuesta.entregado:
            log_evento(
                logger,
                "NOT_INTENTO_FALLIDO",
                nivel=logging.WARNING,
                envio=id_envio,
                canal=canal,
                motivo=respuesta.detalle,
            )
    with motor.begin() as conn:
        if paso.canales:
            paso, _ = _decidir(conn, envio, repository.ahora(conn))
        return (
            repository.soltar(
                conn,
                id_envio,
                token,
                estado=paso.estado or "Pendiente",
                motivo=paso.motivo,
                # Con canales listos, sigue de inmediato
                proximo=paso.proximo,
                nueva_ronda=paso.nueva_ronda,
            )
            and paso.estado is not None
        )


def _decidir(
    conn: Connection, envio: Mapping[str, Any], ahora: datetime
) -> tuple[Paso, dict[Canal, Contacto]]:
    intentos = repository.intentos(conn, int(envio["IdEnvio"]))
    filtro = preferencias.Filtro()
    # Lo que ya se entregó no cambia por una preferencia posterior
    if not any(i.resultado == "Entregado" for i in intentos):
        filtro = _filtro(conn, envio, ahora)
    if filtro.proximo is not None:
        return Paso(proximo=filtro.proximo, motivo=filtro.motivo), {}
    if filtro.motivo is not None:
        return Paso(estado="Omitido", motivo=filtro.motivo), {}
    comercial = envio["Categoria"] == "COMERCIAL"
    if comercial and not envio["Contenidos"]:
        return Paso(estado="Omitido", motivo="SIN_PLANTILLA_APROBADA"), {}
    cobranza = envio["Categoria"] == "COBRANZA"
    if cobranza and not _en_horario(conn, ahora):
        return Paso(proximo=_apertura(conn, ahora), motivo="FUERA_DE_HORARIO"), {}
    contactos = _contactos(conn, envio)
    disponibles = set(contactos) & filtro.canales
    if comercial:
        # Una promoción solo sale con un texto aprobado para ese canal
        disponibles &= envio["Contenidos"].keys()
    if cobranza:
        usados = _cobrados_hoy(conn, envio, ahora)
        disponibles -= usados
        if contactos and not disponibles:
            manana = _inicio_del_dia(ahora) + timedelta(days=1)
            return Paso(
                proximo=_apertura(conn, manana), motivo="LIMITE_DIARIO_COBRANZA"
            ), {}
    guardado = repository.orden(conn, envio["IdCliente"], envio["Evento"])
    base = ORDEN_USUARIO if envio["IdCliente"] is None else ORDEN_SOCIO
    # Los que la preferencia no nombra quedan al final, como alternos
    orden: list[Canal] = [*guardado, *(c for c in base if c not in guardado)]
    paso = siguiente_paso(
        orden,
        intentos,
        vias=int(envio["ViasMinimas"]),
        reintentos=_reintentos(conn, ahora),
        rondas=int(envio["Rondas"]),
        ahora=ahora,
        con_contacto=disponibles,
    )
    return paso, contactos


def _filtro(
    conn: Connection, envio: Mapping[str, Any], ahora: datetime
) -> preferencias.Filtro:
    return preferencias.para_envio(
        conn,
        evento=envio["Evento"],
        categoria=envio["Categoria"],
        id_cliente=envio["IdCliente"],
        monto=envio["Monto"],
        ahora=ahora,
    )


def _adjuntos(referencias: Sequence[Mapping[str, Any]]) -> tuple[Adjunto, ...] | None:
    """Fuera de toda transacción. None si alguno no se pudo leer."""
    try:
        return tuple(
            Adjunto(r["Nombre"], obtener_servicio().leer(r["Clave"]).contenido)
            for r in referencias
        )
    except ErrorDocumento:
        return None


def _contactos(conn: Connection, envio: Mapping[str, Any]) -> dict[Canal, Contacto]:
    """Los destinos vigentes al enviar. El real no se guarda: solo su forma enmascarada."""
    if envio["IdCliente"] is None:
        with get_engine("seguridad").connect() as seguridad:
            correo = repository.correo_usuario(seguridad, int(envio["IdUsuario"]))
        if not correo:
            return {}  # inactivo o inexistente: tampoco recibe avisos en la app
        return {
            "CORREO": _correo(correo),
            "APP": Contacto(f"usuario:{envio['IdUsuario']}", "App del usuario"),
        }
    cliente = repository.contacto_cliente(conn, int(envio["IdCliente"]))
    if cliente is None:
        return {}
    contactos: dict[Canal, Contacto] = {
        "APP": Contacto(f"cliente:{envio['IdCliente']}", "App del cliente")
    }
    correo, telefono = cliente["Email"], (cliente["TelefonoCelular"] or "").strip()
    if (correo or "").endswith("@anonimizado.invalid"):
        return {}
    anterior = repository.contacto_anterior(conn, int(envio["IdEnvio"]))
    if anterior is not None:
        # Aviso al contacto reemplazado: nunca cae en el nuevo
        id_cliente, campo, valor = anterior
        if id_cliente != envio["IdCliente"]:
            return {}
        previos = contactos_anteriores(campo, valor)
        return {**previos, "APP": contactos["APP"]} if previos else {}
    # Cobranza: solo a contactos que el titular dio y validó. El celular aún no guarda
    # esa validación, así que no se usa.
    cobranza = envio["Categoria"] == "COBRANZA"
    if correo and (cliente["EmailVerificado"] or not cobranza):
        contactos["CORREO"] = _correo(correo)
    if telefono and set(telefono) != {"0"} and not cobranza:
        contactos["SMS"] = contactos["WHATSAPP"] = _movil(telefono)
    return contactos


def _movil(valor: str) -> Contacto:
    return Contacto(valor, enmascarar_telefono(valor) or "***")


def _correo(valor: str) -> Contacto:
    return Contacto(valor, (enmascarar_email(valor) or "***")[:120])


# --- Cobranza ----------------------------------------------------------------------


def _local(utc: datetime) -> datetime:
    return utc - DESFASE


def _inicio_del_dia(utc: datetime) -> datetime:
    """La medianoche de Ecuador de ese instante, en UTC."""
    return datetime.combine(_local(utc).date(), hora.min) + DESFASE


def _en_horario(conn: Connection, ahora: datetime) -> bool:
    local = _local(ahora)
    # Un día que no está en el calendario contable no se da por hábil
    return (
        _ABRE <= local.time() < _CIERRA
        and feriados.es_habil(conn, local.date()) is True
    )


def _apertura(conn: Connection, desde: datetime) -> datetime:
    """El próximo inicio de horario en un día hábil, en UTC. Sin calendario cargado,
    las 07h00 del día siguiente, cuando se vuelve a comprobar."""
    local = _local(desde)
    primero = local.date() + timedelta(days=0 if local.time() < _ABRE else 1)
    for dias in range(15):
        fecha = primero + timedelta(days=dias)
        if feriados.es_habil(conn, fecha) is True:
            return datetime.combine(fecha, _ABRE) + DESFASE
    return datetime.combine(primero, _ABRE) + DESFASE


def _cobrados_hoy(
    conn: Connection, envio: Mapping[str, Any], ahora: datetime
) -> set[Canal]:
    inicio = _inicio_del_dia(ahora)
    return repository.cobranza_del_dia(
        conn,
        int(envio["IdEnvio"]),
        int(envio["IdCliente"]),
        inicio,
        inicio + timedelta(days=1),
    )


def _cobranza_permitida(
    conn: Connection, envio: Mapping[str, Any], canal: Canal
) -> bool:
    """Se comprueba otra vez con bloqueo: dos avisos a la vez no cobran dos veces."""
    if envio["Categoria"] != "COBRANZA":
        return True
    if not repository.bloquear_cobranza(conn, int(envio["IdCliente"])):
        return False
    ahora = repository.ahora(conn)
    return _en_horario(conn, ahora) and canal not in _cobrados_hoy(conn, envio, ahora)


# --- Parámetros --------------------------------------------------------------------


def _parametro(conn: Connection, clave: str, fecha: date, omision: object) -> object:
    try:
        return general.valor(conn, clave, fecha)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return omision


def _reintentos(conn: Connection, ahora: datetime) -> int:
    valor = _parametro(
        conn, "NOT_REINTENTOS_POR_CANAL", _local(ahora).date(), _REINTENTOS
    )
    return valor if isinstance(valor, int) else _REINTENTOS


def _conectores(conn: Connection, ahora: datetime) -> dict[Canal, Conector]:
    def disponible(canal: Canal) -> bool:
        clave = f"NOT_SIMULADOR_{canal}_DISPONIBLE"
        return _parametro(conn, clave, _local(ahora).date(), True) is True

    # El valor se lee aquí: el conector no usa la conexión
    estados = {canal: disponible(canal) for canal in CANALES}
    return {c: Simulador(c, lambda c=c: estados[c]) for c in CANALES}


# --- Historial ---------------------------------------------------------------------


def _utc(valor: datetime | None) -> datetime | None:
    return None if valor is None else valor.replace(tzinfo=UTC)


def _item(fila: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id_envio": fila["IdEnvio"],
        "evento": fila["Evento"],
        "categoria": fila["Categoria"],
        "estado": fila["Estado"],
        "motivo_no_envio": fila["MotivoNoEnvio"],
        "id_cliente": fila["IdCliente"],
        "cliente": fila["Cliente"] or None,
        "id_usuario": fila["IdUsuario"],
        "creado_utc": _utc(fila["CreadoUtc"]),
        "fin_utc": _utc(fila["FinUtc"]),
    }


def listar(
    conn: Connection, filtros: FiltrosEnvios, page: int, page_size: int
) -> PageEnvios:
    if filtros.hasta < filtros.desde:
        raise problema(
            422, "RANGO_INVALIDO", "La fecha final no puede ser anterior a la inicial."
        )
    if (filtros.hasta - filtros.desde).days > 366:
        raise problema(422, "RANGO_EXCEDIDO", "Consulte como máximo un año.")
    if filtros.hasta == date.max:
        # El rango termina al empezar el día siguiente, que ya no existe
        raise problema(
            422, "FECHA_FUERA_DE_RANGO", "La fecha final no puede ser el 31/12/9999."
        )
    filas, total = repository.listar(
        conn,
        {
            # Días de Ecuador
            "desde": datetime.combine(filtros.desde, hora.min) + DESFASE,
            "hasta": datetime.combine(filtros.hasta, hora.min)
            + DESFASE
            + timedelta(days=1),
            "cliente": filtros.id_cliente,
            "evento": filtros.evento,
            "canal": filtros.canal,
            "estado": filtros.estado,
        },
        (page - 1) * page_size,
        page_size,
    )
    return PageEnvios(
        items=[EnvioItem(**_item(f)) for f in filas],
        page=page,
        page_size=page_size,
        total=total,
    )


def obtener(conn: Connection, id_envio: int) -> EnvioDetalle:
    encontrado = repository.detalle(conn, id_envio)
    if encontrado is None:
        raise problema(404, "ENVIO_NO_ENCONTRADO", "El envío no existe.")
    fila, intentos, aplazamientos = encontrado
    monto, motivo, contenidos = plantillas_repository.leer_composicion(conn, id_envio)
    return EnvioDetalle(
        **_item(fila),
        remitente=fila["Remitente"],
        asunto=fila["Asunto"],
        texto=fila["Texto"],
        version_plantilla=fila["VersionPlantilla"],
        vias_minimas=fila["ViasMinimas"],
        proximo_utc=_utc(fila["ProximoUtc"]),
        monto=monto,
        motivo_sin_plantilla=motivo,
        contenidos=[
            ContenidoCanal(
                canal=canal,
                asunto=c.asunto,
                texto=c.texto,
                version=plantillas_service.numero_version(conn, c.id_version),
            )
            for canal, c in contenidos.items()
        ],
        intentos=[
            IntentoItem(
                canal=i["Canal"],
                proveedor=i["Proveedor"],
                numero=i["Numero"],
                destino=i["DestinoEnmascarado"],
                resultado=i["Resultado"],
                detalle=i["Detalle"],
                inicio_utc=i["InicioUtc"].replace(tzinfo=UTC),
                fin_utc=_utc(i["FinUtc"]),
            )
            for i in intentos
        ],
        aplazamientos=[
            AplazamientoItem(
                motivo=a["Motivo"],
                registrado_utc=a["RegistradoUtc"].replace(tzinfo=UTC),
                hasta_utc=a["HastaUtc"].replace(tzinfo=UTC),
            )
            for a in aplazamientos
        ],
    )
