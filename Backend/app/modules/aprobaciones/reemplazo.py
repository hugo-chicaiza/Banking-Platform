"""El reemplazo temporal (PAR-I06) en las aprobaciones que no pasan por el motor.

Solo las rutas de RUTAS. El reemplazo actúa con su identidad, su agencia y sus roles:
nada se le suma. Se deja constancia del delegante en la petición; los servicios la
consultan para no dejarle decidir sobre lo del delegante o de quien encargó.
"""

from collections.abc import Iterable

from fastapi import HTTPException, Request

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.secciones import _patron
from app.modules.aprobaciones import encargos
from app.modules.aprobaciones.servicio import Delegacion

_SUPERVISION = frozenset({"SUPERVISOR", "ADMIN"})
_CREDITO = frozenset({"APROBADOR_CREDITO"})
_PERMISO_CREDITO = "cre-solicitar:aprobar"

# Decisiones de un jefe y las lecturas sin las que no puede tomarlas
_DE_SUPERVISION = (
    ("GET", "/boveda/bovedas/{b}/arqueos"),
    ("POST", "/boveda/arqueos/{a}/aprobacion"),
    ("POST", "/boveda/arqueos/{a}/resolucion-novedad"),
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

_MARCA = "encargo"


def _vigentes(
    usuario: Usuario, roles: frozenset[str], permiso: str | None
) -> list[Delegacion]:
    """Encargos de hoy cuyo delegante puede hacer esto en la agencia del reemplazo."""
    from app.modules.aprobaciones import identidad
    from app.modules.aprobaciones.router import servicio
    from app.modules.parametros.service import hoy

    interno = usuario.interno()
    if interno is None or usuario.id_organizacion is None:
        return []
    cola = servicio()
    # La base primero: sin encargo no se consulta al proveedor de identidad
    if not encargos.vigentes(cola.seguridad, interno, hoy()):
        return []
    actor = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    agencia = usuario.agencia()
    return [
        d
        for d in cola.delegaciones(actor, tolerante=True)
        if roles & set(d.delegante.roles)
        and (permiso is None or permiso in d.delegante.permisos)
        and (d.delegante.global_admin or agencia in d.delegante.agencias)
    ]


def aplica(request: Request, usuario: Usuario) -> bool:
    """True si la ruta es delegable y un encargo vigente cubre al usuario. Se llama
    cuando su propio acceso no alcanza."""
    if usadas(usuario):
        return True
    for metodo, patron, roles, permiso in RUTAS:
        if metodo == request.method and patron.fullmatch(request.url.path):
            return usar(usuario, _vigentes(usuario, roles, permiso))
    return False


def usar(usuario: Usuario, delegaciones: list[Delegacion]) -> bool:
    if delegaciones:
        usuario._leidos[_MARCA] = delegaciones
    return bool(delegaciones)


def usadas(usuario: Usuario) -> list[Delegacion]:
    """Vacía cuando el usuario actúa con su propio acceso."""
    return usuario._leidos.get(_MARCA) or []


def jefes(usuario: Usuario) -> list[Delegacion]:
    """Encargos de supervisión, para lo que está asignado a la persona del jefe."""
    return usadas(usuario) or _vigentes(usuario, _SUPERVISION, None)


def de(usuario: Usuario, id_delegante: int) -> Delegacion | None:
    return next(
        (d for d in jefes(usuario) if d.delegante.id_interno == id_delegante), None
    )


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


def ya_votaron_por(usuario: Usuario, actor: int, votantes: set[int]) -> bool:
    """Un puesto no vota dos veces: ni el reemplazo tras el jefe ni al revés."""
    delegantes = {d.delegante.id_interno for d in usadas(usuario)}
    if delegantes & votantes:
        return True
    if not votantes:
        return False
    from app.modules.aprobaciones.router import servicio
    from app.modules.parametros.service import hoy

    sustitutos = encargos.sustitutos_de(servicio().seguridad, actor, hoy())
    return bool(sustitutos & votantes)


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
