"""Aplicación independiente del canal del personal."""

import secrets
import time
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.api.rate_limit import ContadorPeticiones, LimitePeticionesMiddleware

from .canal import ERROR, Canal, contacto_valido

RUTA = "/api/v1/acceso-cliente"
SESION = "sesion_socio"
EQUIPO = "navegador_socio"


class Inicio(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    accion: Literal[
        "alta", "ingreso", "recuperar", "clave", "celular", "correo", "revocar"
    ]
    usuario: str = Field(default="", pattern="^[a-zA-Z0-9]{0,64}$")
    clave: str = Field(default="", max_length=128, repr=False)
    invitacion: str = Field(default="", max_length=64, repr=False)
    valor: str = Field(default="", max_length=254, repr=False)


class Confirmacion(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    referencia: str = Field(min_length=43, max_length=43, repr=False)
    codigo: str = Field(pattern="^[0-9]{8}$", repr=False)
    extra: str = Field(default="", pattern="^([0-9]{8})?$", repr=False)
    nueva: str = Field(default="", max_length=128, repr=False)


def crear_app(canal: Canal, origen: str) -> FastAPI:
    seguro = origen.startswith("https://")
    if not seguro and origen != "http://127.0.0.1:5173":
        raise ValueError("El canal requiere HTTPS")
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.add_middleware(
        LimitePeticionesMiddleware,
        lectura=60,
        escritura=24,
        sensible=12,
        contador_peticiones=ContadorPeticiones(),
    )

    @app.middleware("http")
    async def proteger(request: Request, call_next):
        if request.method != "GET" and request.headers.get("origin") != origen:
            return JSONResponse({"mensaje": ERROR}, status_code=403)
        respuesta = await call_next(request)
        respuesta.headers["Cache-Control"] = "no-store"
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        return respuesta

    @app.exception_handler(RequestValidationError)
    async def invalida(request: Request, exc: RequestValidationError):
        return JSONResponse(
            {"mensaje": "Revisa el formato de los datos."}, status_code=422
        )

    def cookie(r: JSONResponse, nombre: str, valor: str, duracion: int | None = None):
        r.set_cookie(
            nombre,
            valor,
            path=RUTA,
            httponly=True,
            secure=seguro,
            samesite="strict",
            max_age=duracion,
        )

    @app.post(RUTA + "/iniciar")
    def iniciar(datos: Inicio, request: Request):
        inicio = time.monotonic()
        navegador = request.cookies.get(EQUIPO) or secrets.token_urlsafe(32)
        if not contacto_valido(datos.accion, datos.valor):
            return JSONResponse(
                {"mensaje": "Revisa el nuevo contacto."}, status_code=422
            )
        ref = canal.iniciar(
            navegador=navegador,
            sesion=request.cookies.get(SESION, ""),
            **datos.model_dump(),
        )
        # Igualar el coste habitual de las rutas públicas incluso para alias inexistentes.
        time.sleep(max(0, 0.25 - (time.monotonic() - inicio)))
        r = JSONResponse({"referencia": ref})
        if not request.cookies.get(EQUIPO):
            cookie(r, EQUIPO, navegador, 365 * 86400)
        return r

    @app.post(RUTA + "/confirmar")
    def confirmar(datos: Confirmacion, request: Request):
        resultado = canal.confirmar(
            navegador=request.cookies.get(EQUIPO, ""),
            sesion=request.cookies.get(SESION, ""),
            **datos.model_dump(),
        )
        r = JSONResponse(
            {"mensaje": resultado.mensaje}, status_code=200 if resultado.ok else 400
        )
        if resultado.sesion:
            cookie(r, SESION, resultado.sesion)
        elif resultado.ok:
            r.delete_cookie(SESION, path=RUTA)
        return r

    @app.get(RUTA + "/estado")
    def estado(request: Request):
        datos = canal.estado(
            request.cookies.get(SESION, ""), request.cookies.get(EQUIPO, "")
        )
        return JSONResponse(datos, status_code=200 if datos else 401)

    @app.post(RUTA + "/salir")
    def salir(request: Request):
        canal.estado(
            request.cookies.get(SESION, ""), request.cookies.get(EQUIPO, ""), salir=True
        )
        r = JSONResponse({"mensaje": "Sesión cerrada"})
        r.delete_cookie(SESION, path=RUTA)
        return r

    return app
