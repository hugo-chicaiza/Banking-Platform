"""El reemplazo temporal (PAR-I06) en las aprobaciones que no pasan por el motor.

Solo las rutas de RUTAS. El reemplazo actúa con su identidad, su agencia y sus roles:
nada se le suma. Se deja constancia del delegante en la petición; los servicios la
consultan para no dejarle decidir sobre lo del delegante o de quien encargó.
"""

import logging
from collections.abc import Iterable
from datetime import date, datetime
from typing import cast

from fastapi import HTTPException, Request
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.secciones import _patron
from app.modules.aprobaciones import encargos
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.servicio import Delegacion

_SUPERVISION = frozenset({"SUPERVISOR", "ADMIN"})
_CREDITO = frozenset({"APROBADOR_CREDITO"})
_PERMISO_CREDITO = "cre-solicitar:aprobar"

# Decisiones de un jefe y las lecturas sin las que no puede tomarlas
_DE_SUPERVISION = (
    ("GET", "/boveda/bovedas/{b}/arqueos"),
    ("POST", "/boveda/arqueos/{a}/aprobacion"),
    ("POST", "/boveda/arqueos/{a}/resolucion-novedad"),
    ("GET", "/boveda/bovedas"),
    ("GET", "/boveda/bovedas/{b}"),
    # Nombres de las ventanillas en cierres y dotaciones
    ("GET", "/caja/cajas-fisicas"),
    ("GET", "/caja/jornadas"),
    ("GET", "/caja/jornadas/{j}"),
    ("GET", "/boveda/solicitudes-movimiento"),
    ("GET", "/boveda/solicitudes-movimiento/{s}"),
    ("POST", "/boveda/solicitudes-movimiento/{s}/aprobacion"),
    ("POST", "/boveda/solicitudes-movimiento/{s}/rechazo"),
    ("GET", "/caja/jornadas/{j}/cuadre"),
    ("POST", "/caja/jornadas/{j}/cuadre/autorizacion"),
    ("GET", "/caja/jornadas/{j}/solicitudes-dotacion"),
    ("POST", "/caja/solicitudes-dotacion/{s}/confirmacion"),
    ("POST", "/caja/solicitudes-dotacion/{s}/rechazo"),
    ("GET", "/caja/jornadas/{j}/solicitudes-devolucion"),
    ("POST", "/caja/jornadas/{j}/devoluciones"),
)
_DE_CREDITO = (
    ("GET", "/creditos/solicitudes"),
    ("GET", "/creditos/solicitudes/{s}"),
    ("GET", "/creditos/solicitudes/{s}/expediente-aprobacion"),
    ("POST", "/creditos/solicitudes/{s}/resolucion"),
    ("GET", "/creditos/refinanciaciones/pendientes"),
    ("POST", "/creditos/{c}/refinanciaciones/{r}/decision"),
)
RUTAS = tuple(
    (metodo, _patron("/api/v1" + ruta), roles, permiso)
    for rutas, roles, permiso in (
        (_DE_SUPERVISION, _SUPERVISION, None),
        (_DE_CREDITO, _CREDITO, _PERMISO_CREDITO),
    )
    for metodo, ruta in rutas
)

_MARCA, _JEFES = "encargo", "jefes"

logger = logging.getLogger(__name__)
# Lo que un servicio consulta sin tener la petición (el id de la ruta no importa)
Ruta = tuple[str, str]
CONFIRMAR_DOTACION: Ruta = ("POST", "/api/v1/caja/solicitudes-dotacion/0/confirmacion")
CONFIRMAR_DEVOLUCION: Ruta = ("POST", "/api/v1/caja/jornadas/0/devoluciones")
VER_JORNADA: Ruta = ("GET", "/api/v1/caja/jornadas/0")
VER_SOLICITUDES: Ruta = ("GET", "/api/v1/creditos/solicitudes")
VER_CUADRE: Ruta = ("GET", "/api/v1/caja/jornadas/0/cuadre")
VER_DOTACIONES: Ruta = ("GET", "/api/v1/caja/jornadas/0/solicitudes-dotacion")
VER_DEVOLUCIONES: Ruta = ("GET", "/api/v1/caja/jornadas/0/solicitudes-devolucion")


def _encargos_de(
    seguridad: Engine, interno: int, fecha: date
) -> list[encargos.Encargo]:
    return encargos.vigentes(seguridad, interno, fecha)


def _del_usuario(usuario: Usuario) -> list[Delegacion]:
    """Encargos de hoy a favor del usuario cuyo delegante cubre su agencia."""
    from app.modules.aprobaciones import identidad
    from app.modules.aprobaciones.router import servicio
    from app.modules.parametros.service import hoy

    interno = usuario.interno()
    if interno is None or usuario.id_organizacion is None:
        return []
    cola = servicio()
    # La base primero: sin encargo no se consulta al proveedor de identidad
    if not _encargos_de(cola.seguridad, interno, hoy()):
        return []
    actor = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    agencia = usuario.agencia()
    return [
        d
        for d in cola.delegaciones(actor, tolerante=True)
        if d.delegante.global_admin or agencia in d.delegante.agencias
    ]


def _puede(
    delegante: Actor, roles: frozenset[str], permiso: str | None, ruta: Ruta
) -> bool:
    from app.modules.seguridad import funciones
    from app.modules.seguridad.funciones_catalogo import funcion_api

    # Con el modelo de funciones, manda lo que hoy tenga habilitado el jefe
    funcion = funcion_api(*ruta) if funciones.activa() else None
    if funcion is not None:
        return funcion in funciones.efectivos(cast("Usuario", delegante)).funciones
    return bool(roles & set(delegante.roles)) and (
        permiso is None or permiso in delegante.permisos
    )


def _vigentes(
    usuario: Usuario, roles: frozenset[str], permiso: str | None, ruta: Ruta
) -> list[Delegacion]:
    """Encargos de hoy cuyo delegante puede hacer esto en la agencia del reemplazo."""
    return [
        d for d in _del_usuario(usuario) if _puede(d.delegante, roles, permiso, ruta)
    ]


# Decisiones que la pantalla puede ofrecer; el permiso de cada una sale de RUTAS
ACCIONES: dict[str, Ruta] = {
    clave: ("POST", "/api/v1" + ruta)
    for clave, ruta in (
        ("boveda.arqueo.aprobar", "/boveda/arqueos/0/aprobacion"),
        ("boveda.novedad.resolver", "/boveda/arqueos/0/resolucion-novedad"),
        ("boveda.movimiento.aprobar", "/boveda/solicitudes-movimiento/0/aprobacion"),
        ("boveda.movimiento.rechazar", "/boveda/solicitudes-movimiento/0/rechazo"),
        ("caja.cuadre.autorizar", "/caja/jornadas/0/cuadre/autorizacion"),
        ("caja.dotacion.confirmar", "/caja/solicitudes-dotacion/0/confirmacion"),
        ("caja.dotacion.rechazar", "/caja/solicitudes-dotacion/0/rechazo"),
        ("caja.devolucion.confirmar", "/caja/jornadas/0/devoluciones"),
        ("creditos.solicitud.resolver", "/creditos/solicitudes/0/resolucion"),
        (
            "creditos.refinanciacion.decidir",
            "/creditos/0/refinanciaciones/0/decision",
        ),
    )
}


def mios(usuario: Usuario) -> list[tuple[Delegacion, list[str]]]:
    """Qué puede decidir hoy por cada encargo, con las mismas reglas que `aplica`.
    Se omiten los encargos que no delegan ninguna de estas acciones."""
    resultado = []
    for delegacion in _del_usuario(usuario):
        acciones = [
            clave
            for clave, ruta in ACCIONES.items()
            for metodo, patron, roles, permiso in RUTAS
            if metodo == ruta[0]
            and patron.fullmatch(ruta[1])
            and _puede(delegacion.delegante, roles, permiso, ruta)
        ]
        if acciones:
            resultado.append((delegacion, acciones))
    return resultado


def aplica(request: Request, usuario: Usuario) -> bool:
    """True si la ruta es delegable y un encargo vigente cubre al usuario. Se llama
    cuando su propio acceso no alcanza."""
    if usadas(usuario):
        return True
    for metodo, patron, roles, permiso in RUTAS:
        if metodo == request.method and patron.fullmatch(request.url.path):
            ruta = (request.method, request.url.path)
            return usar(usuario, _vigentes(usuario, roles, permiso, ruta))
    return False


def usar(usuario: Usuario, delegaciones: list[Delegacion]) -> bool:
    if delegaciones:
        usuario._leidos[_MARCA] = delegaciones
    return bool(delegaciones)


def usadas(usuario: Usuario) -> list[Delegacion]:
    """Vacía cuando el usuario actúa con su propio acceso."""
    return usuario._leidos.get(_MARCA) or []


def jefes(usuario: Usuario, ruta: Ruta) -> list[Delegacion]:
    """Encargos de supervisión, para lo que está asignado a la persona del jefe.

    Consulta al proveedor de identidad: se llama antes de abrir la transacción.
    """
    if usadas(usuario):
        return usadas(usuario)
    if _JEFES not in usuario._leidos:
        usuario._leidos[_JEFES] = _sin_bloquear(usuario, _SUPERVISION, None, ruta)
    return usuario._leidos[_JEFES]


def jefes_de_credito(usuario: Usuario, ruta: Ruta) -> list[Delegacion]:
    return usadas(usuario) or _sin_bloquear(usuario, _CREDITO, _PERMISO_CREDITO, ruta)


def acceso_de_credito(usuario: Usuario, accion: str) -> list[Delegacion] | None:
    """Con qué puede decidir `accion`: [] con su propio acceso, los encargos si
    reemplaza y None si no puede."""
    if "APROBADOR_CREDITO" in usuario.roles and _PERMISO_CREDITO in usuario.permisos:
        return []
    try:
        return jefes_de_credito(usuario, ACCIONES[accion]) or None
    except SQLAlchemyError:
        # Solo sirve para anunciar puedeDecidir: la consulta sigue sin ello
        logger.warning("encargo: no se pudo comprobar", exc_info=True)
        return None


def _sin_bloquear(
    usuario: Usuario, roles: frozenset[str], permiso: str | None, ruta: Ruta
) -> list[Delegacion]:
    """El usuario ya entra con su acceso: si el proveedor de identidad falla, el
    encargo no cuenta y conserva lo propio."""
    try:
        return _vigentes(usuario, roles, permiso, ruta)
    except HTTPException as error:
        if error.status_code != 503:
            raise
        return []


def de(usuario: Usuario, id_delegante: int, ruta: Ruta) -> Delegacion | None:
    return next(
        (d for d in jefes(usuario, ruta) if d.delegante.id_interno == id_delegante),
        None,
    )


def para_leer(usuario: Usuario, ruta: Ruta) -> None:
    """Quien tiene acceso de cajero pero reemplaza al jefe lee como supervisor."""
    if not {"SUPERVISOR", "ADMIN"} & set(usuario.roles):
        usar(usuario, jefes(usuario, ruta))


def exigir_ajeno(usuario: Usuario, participantes: Iterable[int | None]) -> None:
    """Separación de funciones: por encargo no se decide sobre algo del delegante ni
    de quien registró o aprobó el encargo."""
    vetados: set[int] = set()
    for delegacion in usadas(usuario):
        vetados |= delegacion.autores | {delegacion.delegante.id_interno}
    if vetados.intersection(participantes):
        raise problema(
            403,
            "SEPARACION_FUNCIONES_ENCARGO",
            "No puede decidir por encargo sobre algo del delegante o de quien "
            "registró o aprobó el encargo.",
        )


def puesto_libre(usuario: Usuario, actor: int, ocupados: set[int]) -> int | None:
    """Un puesto no vota dos veces. Devuelve el delegante por el que se vota (None:
    voto propio); 409 si la persona o el puesto ya decidieron."""
    libres = [d for d in usadas(usuario) if d.delegante.id_interno not in ocupados]
    if actor in ocupados or (usadas(usuario) and not libres):
        raise problema(
            409, "DECISION_DUPLICADA", "El aprobador ya emitio una decision."
        )
    if not libres:
        return None
    usar(usuario, libres[:1])
    return libres[0].delegante.id_interno


def _reemplazaba(delegante: int, sustituto: int, fecha: date) -> bool:
    from app.modules.aprobaciones.router import servicio

    return encargos.reemplazaba(servicio().seguridad, delegante, sustituto, fecha)


def exigir_otro_custodio(
    actor: int, aprobador: int | None, aprobado: datetime | None
) -> None:
    """Lo que aprobó su reemplazo no lo entrega ni lo recibe el delegante."""
    if aprobador is None or aprobado is None or aprobador == actor:
        return
    if _reemplazaba(actor, aprobador, aprobado.date()):
        raise problema(
            403,
            "SEPARACION_FUNCIONES_ENCARGO",
            "Lo aprobó quien le reemplazaba: debe entregarlo o recibirlo otra persona.",
        )


def confirmar(usuario: Usuario) -> list[dict[str, object]]:
    """Constancia para el evento. Revocado o vencido desde la comprobación: no decide."""
    from app.modules.aprobaciones.router import servicio
    from app.modules.parametros.service import hoy

    delegaciones = usadas(usuario)
    if not delegaciones:
        return []
    cola = servicio()
    with cola.seguridad.connect() as conn:
        if not all(
            encargos.sigue_vigente(conn, d.id_encargo, hoy()) for d in delegaciones
        ):
            raise HTTPException(
                403,
                {"code": "SIN_PERMISO", "message": "El encargo ya no está vigente."},
            )
    return [d.constancia() for d in delegaciones]
