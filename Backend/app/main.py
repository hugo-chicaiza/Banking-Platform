from http import HTTPStatus

from fastapi import Depends, FastAPI, Request, Response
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
from app.core.config.settings import get_settings
from app.core.security.audit import AccesoDenegadoMiddleware
from app.core.security.auth import require_auth
from app.modules.aprobaciones.router import router as aprobaciones_router
from app.modules.atm.redes_router import router as atm_redes_router
from app.modules.atm.router import router as atm_router
from app.modules.atm.simulador_router import router as atm_simulador_router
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
from app.modules.organizacion.router import router as organizacion_router
from app.modules.organizacion.router import router_publico as institucion_router
from app.modules.parametros.mantenimiento import historial_auditoria_router
from app.modules.parametros.router import router as parametros_router
from app.modules.plataforma.router import router as plataforma_router
from app.modules.productos.router import router as productos_router
from app.modules.reportes.router import router as reportes_router
from app.modules.seguridad.router import router as seguridad_router
from app.modules.sistema.router import router as sistema_router
from app.modules.tarjetas.router import router as tarjetas_router
from app.modules.tarjetas.router import router_pruebas as tarjetas_pruebas_router
from app.modules.transacciones.router import router as transacciones_router
from app.smoke_test import router as smoke_test_router  # SMOKE-TEST: borrar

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
app.include_router(clientes_router, prefix=API_V1)
app.include_router(contabilidad_router, prefix=API_V1)
app.include_router(creditos_router, prefix=API_V1)
app.include_router(cuentas_router, prefix=API_V1)
app.include_router(cierre_cuentas_router, prefix=API_V1)
app.include_router(aportes_router, prefix=API_V1)
app.include_router(retenciones_router, prefix=API_V1)
app.include_router(organizacion_router, prefix=API_V1)
app.include_router(institucion_router, prefix=API_V1)
app.include_router(parametros_router, prefix=API_V1)
app.include_router(plataforma_router, prefix=API_V1)
app.include_router(historial_auditoria_router, prefix=API_V1)
app.include_router(productos_router, prefix=API_V1)
app.include_router(seguridad_router, prefix=API_V1)
app.include_router(tarjetas_router, prefix=API_V1)
app.include_router(caja_router, prefix=API_V1)
app.include_router(boveda_router, prefix=API_V1)
app.include_router(transacciones_router, prefix=API_V1)
app.include_router(atm_router, prefix=API_V1)
app.include_router(atm_terminales_router, prefix=API_V1)
app.include_router(atm_simulador_router, prefix=API_V1)
app.include_router(atm_redes_router, prefix=API_V1)
app.include_router(auditoria_router, prefix=API_V1)
app.include_router(reportes_router, prefix=API_V1)
app.include_router(sistema_router, prefix=API_V1)
# PIN pad simulado: su dependencia devuelve 404 fuera de development/test.
app.include_router(tarjetas_pruebas_router, prefix=API_V1)

# Público a propósito: verifica el despliegue sin sesión (fuera de /api, sin require_auth)
app.include_router(smoke_test_router)  # SMOKE-TEST: borrar
