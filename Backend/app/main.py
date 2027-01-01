from http import HTTPStatus

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# TODO: Estos imports comentados venían de develop al realizar el merge, pero no se usan en main.py. Revisar si se pueden borrar.
# from app.core.config import get_settings
# from app.core.middleware import TraceIdMiddleware
# from app.core.rate_limit import LimitePeticionesMiddleware
from app.core.api.errors import respuesta_problema
from app.core.api.middleware import (
    HstsMiddleware,
    SoloProxyMiddleware,
    TraceIdMiddleware,
)
from app.core.api.rate_limit import LimitePeticionesMiddleware
from app.core.config.logs import configurar_logging
from app.core.config.opcionales import si_viene
from app.core.config.settings import get_settings
from app.core.security.audit import AccesoDenegadoMiddleware
from app.core.security.auth import require_auth
from app.core.security.modulos import require_modulo
from app.modules.aprobaciones.router import router as aprobaciones_router
from app.modules.atm.redes_router import router as atm_redes_router
from app.modules.atm.router import router as atm_router
from app.modules.atm.terminales_router import router as atm_terminales_router
from app.modules.auditoria.router import router as auditoria_router
from app.modules.auth.router import directorio_router, router_usuarios
from app.modules.auth.router import router as auth_router
from app.modules.boveda.router import router as boveda_router
from app.modules.caja.router import router as caja_router
from app.modules.catalogos.router import router as catalogos_router
from app.modules.clientes.router import router as clientes_router
from app.modules.contabilidad.router import router as contabilidad_router
from app.modules.creditos.router import router as creditos_router
from app.modules.cuentas.aportes_api import router as aportes_router
from app.modules.cuentas.cierre_api import router as cierre_cuentas_router
from app.modules.cuentas.retenciones_api import router as retenciones_router
from app.modules.cuentas.router import router as cuentas_router
from app.modules.notificaciones.alertas_router import router as alertas_negocio_router
from app.modules.notificaciones.plantillas_router import (
    router as plantillas_avisos_router,
)
from app.modules.notificaciones.preferencias_router import (
    router as preferencias_avisos_router,
)
from app.modules.notificaciones.router import router as notificaciones_router
from app.modules.organizacion.comites import router as comites_router
from app.modules.organizacion.expediente import router as expediente_router
from app.modules.organizacion.gobierno import router as gobierno_router
from app.modules.organizacion.organigrama import router as organigrama_router
from app.modules.organizacion.router import router as organizacion_router
from app.modules.organizacion.router import router_publico as institucion_router
from app.modules.parametros.mantenimiento import historial_auditoria_router
from app.modules.parametros.router import router as parametros_router
from app.modules.plataforma.router import catalogo_router as modulos_router
from app.modules.plataforma.router import router as plataforma_router
from app.modules.productos.router import router as productos_router
from app.modules.reportes.router import router as reportes_router
from app.modules.seguridad.router import router as seguridad_router
from app.modules.sistema.absorciones.router import router as absorciones_router
from app.modules.sistema.lotes.router import router as lotes_router
from app.modules.sistema.router import router as sistema_router
from app.modules.tarjetas.router import router as tarjetas_router
from app.modules.transacciones.router import router as transacciones_router
from app.modules.verificacion.router import router as verificacion_router

settings = get_settings()
is_prod = settings.app_env == "production"
# Antes de crear la app, para que los mensajes del arranque ya salgan con el formato
configurar_logging(settings.log_level, settings.log_formato)

app = FastAPI(
    title=settings.app_name,
    # ASVS V14: no exponer documentación de la API en producción
    # Bajo /api para que el proxy del FE (Vite en local, Cloudflare en Azure) también la
    # sirva: así /api/docs usa la cookie de sesión del dominio del FE
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

if not is_prod:

    @app.get(
        "/api/openapi.json",
        include_in_schema=False,
        dependencies=[Depends(require_auth)],
    )
    def esquema_api(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return app.openapi()

    @app.get("/api/docs", include_in_schema=False, dependencies=[Depends(require_auth)])
    def documentacion_api(request: Request) -> HTMLResponse:
        root_path = request.scope.get("root_path", "").rstrip("/")
        response = get_swagger_ui_html(
            openapi_url=f"{root_path}/api/openapi.json",
            title=f"{app.title} - Swagger UI",
        )
        response.headers["Cache-Control"] = "no-store"
        return response


# Primero en agregarse, último en ejecutarse: ya tiene el traceId y no audita los 429
app.add_middleware(AccesoDenegadoMiddleware)
if settings.limite_peticiones_activo:
    app.add_middleware(
        LimitePeticionesMiddleware,
        lectura=settings.limite_lectura_por_minuto,
        escritura=settings.limite_escritura_por_minuto,
        sensible=settings.limite_sensible_por_minuto,
    )
# Fuera de development: en localhost el navegador recordaría HSTS para otros proyectos
if settings.app_env != "development":
    app.add_middleware(HstsMiddleware)
# ASVS 4.1.3: en Azure, solo tráfico que llega por el Worker con el secreto compartido
if settings.proxy_exigido:
    app.add_middleware(SoloProxyMiddleware)
# Debe ir de último: se ejecuta primero el último agregado y así el 429 lleva traceId
app.add_middleware(TraceIdMiddleware)

API_V1 = "/api/v1"


def _incluir(router: APIRouter, modulo: str) -> None:
    """Router de un módulo contratable: 403 si la entidad no lo tiene."""
    app.include_router(
        router, prefix=API_V1, dependencies=[Depends(require_modulo(modulo))]
    )


@app.exception_handler(StarletteHTTPException)
async def error_de_enrutamiento(
    request: Request, exc: StarletteHTTPException
) -> Response:
    path = request.url.path
    if exc.status_code in {404, 405} and any(
        path == prefijo or path.startswith(prefijo + "/")
        for prefijo in (f"{API_V1}/contabilidad", f"{API_V1}/caja")
    ):
        return respuesta_problema(
            request.scope,
            exc.status_code,
            f"HTTP_{exc.status_code}",
            HTTPStatus(exc.status_code).phrase,
            headers=exc.headers,
        )
    return await http_exception_handler(request, exc)


app.include_router(auth_router, prefix=API_V1)
app.include_router(aprobaciones_router, prefix=API_V1)
app.include_router(router_usuarios, prefix=API_V1)
app.include_router(directorio_router, prefix=API_V1)
app.include_router(catalogos_router, prefix=API_V1)
_incluir(clientes_router, "clientes")
_incluir(contabilidad_router, "contabilidad")
_incluir(creditos_router, "creditos")
_incluir(cuentas_router, "cuentas")
_incluir(cierre_cuentas_router, "cuentas")
_incluir(aportes_router, "cuentas")
_incluir(retenciones_router, "cuentas")
app.include_router(organizacion_router, prefix=API_V1)
app.include_router(organigrama_router, prefix=API_V1)
app.include_router(gobierno_router, prefix=API_V1)
app.include_router(comites_router, prefix=API_V1)
app.include_router(expediente_router, prefix=API_V1)
app.include_router(institucion_router, prefix=API_V1)
app.include_router(verificacion_router, prefix=API_V1)
app.include_router(parametros_router, prefix=API_V1)
app.include_router(plataforma_router, prefix=API_V1)
app.include_router(modulos_router, prefix=API_V1)
app.include_router(historial_auditoria_router, prefix=API_V1)
_incluir(productos_router, "productos")
app.include_router(seguridad_router, prefix=API_V1)
_incluir(tarjetas_router, "tarjetas")
_incluir(caja_router, "caja")
_incluir(boveda_router, "boveda")
_incluir(transacciones_router, "transacciones")
# Sin sesión de WorkOS: el módulo se comprueba tras la credencial de la terminal
app.include_router(atm_router, prefix=API_V1)
_incluir(atm_terminales_router, "atm")
# Solo desarrollo: el artefacto de producción no trae estos archivos (.github/empaquetar.py)
if simulador := si_viene("app.modules.atm.simulador_router"):
    _incluir(simulador.router, "atm")
_incluir(atm_redes_router, "atm")
app.include_router(auditoria_router, prefix=API_V1)
_incluir(reportes_router, "reportes")
app.include_router(sistema_router, prefix=API_V1)
app.include_router(lotes_router, prefix=API_V1)
app.include_router(absorciones_router, prefix=API_V1)
app.include_router(notificaciones_router, prefix=API_V1)
app.include_router(plantillas_avisos_router, prefix=API_V1)
app.include_router(preferencias_avisos_router, prefix=API_V1)
app.include_router(alertas_negocio_router, prefix=API_V1)
# PIN pad simulado: su dependencia devuelve 404 fuera de development/test.
if pruebas := si_viene("app.modules.tarjetas.pruebas_router"):
    app.include_router(pruebas.router_pruebas, prefix=API_V1)

# Público a propósito: verifica el despliegue sin sesión (fuera de /api, sin require_auth)
if smoke := si_viene("app.smoke_test"):  # SMOKE-TEST: borrar
    app.include_router(smoke.router)
