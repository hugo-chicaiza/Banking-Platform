"""Traza por grupo de endpoints: cada petición deja una línea `evento=` con su traceId.

Se declara una vez en el router (`dependencies=[trazar(...)]`) y cubre todas sus rutas:

- Toda petición escribe `evento=<GRUPO>_CONSULTA` (GET) u `<GRUPO>_OPERACION` (el resto)
  con método, ruta (plantilla con el nombre de los parámetros, sin valores de búsqueda),
  usuario, status, resultado y el código de error si lo hubo. El formateador agrega
  `trace=<id>`, el mismo de X-Request-Id y de los errores.
- Con `auditar=True` (o un conjunto de rutas), las consultas también quedan en la
  bitácora como `<GRUPO>_CONSULTADO` (Informativo), con el traceId como correlación.
  Las operaciones ya tienen su propio evento de auditoría, con la misma correlación.

La dependencia solo deja la traza anotada en la petición; la cierra TraceIdMiddleware
cuando conoce el status final. ProblemDetailsRoute convierte los errores en respuestas
antes de que una dependencia con yield los vea, así que el resultado se toma del status.
"""

import logging
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.params import Depends as DependsParam

from app.core.api.errors import CODIGO_ERROR
from app.core.api.middleware import CIERRE_TRAZA, ip_cliente
from app.core.security import audit
from app.core.security.auth import Usuario, require_auth
from app.core.trazabilidad import log_evento

logger = logging.getLogger("app.trazas")

_LECTURAS = frozenset({"GET", "HEAD"})


def _ruta(request: Request) -> str:
    """Ruta completa con el nombre de cada parámetro (/api/v1/clientes/{idCliente}).

    En las rutas de subrouters, `scope["route"].path` es relativo al subrouter; por eso se
    arma desde la URL y los valores de ruta (ids) se reemplazan por su nombre."""
    nombres = {str(v): k for k, v in request.path_params.items()}
    return "/".join(
        "{" + nombres[parte] + "}" if parte in nombres else parte
        for parte in request.url.path.split("/")
    )


def _en(ruta: str, rutas: frozenset[str]) -> bool:
    return any(ruta.endswith(r) for r in rutas)


def _id_registro(request: Request) -> str | None:
    # El primer parámetro de ruta (idCliente, idUsuario, rol...): ids, nunca búsquedas
    valores = list(request.path_params.values())
    return str(valores[0])[:64] if valores else None


def _agencia(usuario: Usuario) -> str | None:
    # La que la ruta ya leyó en esta petición, sin consultar la base; si no la leyó,
    # el escritor la toma del contexto de la sesión, la asignada o la Matriz
    valor = usuario._leidos.get("agencia", usuario.id_agencia)
    return valor if isinstance(valor, str) else None


def trazar(
    grupo: str,
    tabla: str,
    *,
    auditar: bool | frozenset[str] = False,
    consultas: frozenset[str] = frozenset(),
    referenciar_fallos: bool = True,
    id_de: Callable[[Request], str | None] = _id_registro,
) -> DependsParam:
    """Dependencia de router. `auditar`: todas las consultas (True) o solo esas rutas.
    `consultas`: rutas POST que solo leen (búsquedas). Cada ruta se compara con el final
    de la plantilla (sin /api/v1), p. ej. "/clientes/busqueda". `id_de`: qué id queda en
    la bitácora cuando no basta el primer parámetro."""

    def dependencia(
        request: Request, usuario: Annotated[Usuario, Depends(require_auth)]
    ) -> None:
        ruta = _ruta(request)
        lectura = request.method in _LECTURAS or _en(ruta, consultas)
        auditada = lectura and (
            auditar if isinstance(auditar, bool) else _en(ruta, auditar)
        )
        estado = request.scope.setdefault("state", {})
        estado[CIERRE_TRAZA] = _cierre(
            evento=f"{grupo}_CONSULTA" if lectura else f"{grupo}_OPERACION",
            accion=f"{grupo}_CONSULTADO" if auditada else None,
            tabla=tabla,
            usuario=usuario,
            metodo=request.method,
            ruta=ruta,
            ip=ip_cliente(request.scope),
            id_registro=id_de(request),
            referenciar_fallos=referenciar_fallos,
            estado=estado,
        )

    return Depends(dependencia)


def _cierre(
    *,
    evento: str,
    accion: str | None,
    tabla: str,
    usuario: Usuario,
    metodo: str,
    ruta: str,
    ip: str,
    id_registro: str | None,
    referenciar_fallos: bool,
    estado: dict[str, Any],
) -> Callable[[int], None]:
    def cerrar(status: int) -> None:
        exitoso = status < 400
        motivo = None if exitoso else str(estado.get(CODIGO_ERROR) or status)
        log_evento(
            logger,
            evento,
            nivel=logging.INFO if exitoso else logging.WARNING,
            metodo=metodo,
            ruta=ruta,
            usuario=usuario.id_usuario,
            status=status,
            resultado="Exitoso" if exitoso else "Fallido",
            motivo=motivo,
        )
        if accion is None:
            return
        # El cierre de la traza no abre otra conexión para resolver al actor.
        interno = usuario.interno(solo_si_leido=True)
        descripcion = f"{metodo} {ruta}"
        if not exitoso:
            descripcion += f" motivo={motivo}"
        if interno is None:
            descripcion += f" usuario={usuario.id_usuario}"
        audit.registrar(
            audit.EventoAuditoria(
                accion=accion,
                tabla=tabla,
                id_registro=id_registro if exitoso or referenciar_fallos else None,
                resultado="Exitoso" if exitoso else "Fallido",
                usuario=interno,
                ip=ip,
                descripcion=descripcion,
                roles=usuario.roles_texto(),
                agencia=_agencia(usuario),
                sesion=getattr(usuario, "id_sesion", None),
                sujeto=usuario.id_usuario,
            )
        )

    return cerrar
