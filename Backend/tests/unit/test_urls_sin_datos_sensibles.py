"""Ningún endpoint lleva datos sensibles en la URL (ruta o query string).

La URL queda en los logs del proxy (Cloudflare Worker, Azure App Service), en el
historial del navegador y en la cabecera Referer. Los datos personales o financieros
viajan en el cuerpo de un POST, como POST /api/v1/clientes/busqueda (ASVS 14.2.1).

La prueba recorre el contrato OpenAPI que genera el código, el mismo que publica
Swagger: una ruta nueva con un parámetro sensible rompe el pipeline. Las rutas que ya
estaban mal quedan en PENDIENTES hasta corregirlas; al corregir una, se quita de la
lista (la prueba avisa si sobra).
"""

import re

import pytest

from app.main import app

# Nombres de parámetro (sin mayúsculas ni separadores) que delatan un dato sensible
SENSIBLES = re.compile(
    r"^(identificacion|cedula|ruc|pasaporte|numerodocumento|documentoidentidad"
    r"|email|correo|telefono|celular|telefonoconvencional|telefonocelular"
    r"|nombre|nombres|apellido|apellidos|razonsocial|nombrecompleto"
    r"|fechanacimiento|direccion|calledireccion"
    r"|numerocuenta|cuentabancaria|iban"
    r"|pan|numerotarjeta|tarjeta|cvv|cvc|pin|pinblock"
    r"|password|contrasena|contraseña|token|accesstoken|refreshtoken|secreto|secret)$"
)

# Deuda conocida (informe de URLs del 29/11/2026). Quitar cada una al corregirla.
PENDIENTES = {
    ("GET", "/api/v1/cuentas", "numeroCuenta"),
    ("GET", "/api/v1/usuarios", "nombre"),
    ("GET", "/api/v1/seguridad/directorio-usuarios", "nombre"),
}


def _normalizar(nombre: str) -> str:
    return re.sub(r"[^a-z0-9ñ]", "", nombre.lower())


def _parametros_en_url() -> set[tuple[str, str, str]]:
    encontrados = set()
    for ruta, operaciones in app.openapi()["paths"].items():
        for metodo, operacion in operaciones.items():
            if not isinstance(operacion, dict):
                continue
            for parametro in operacion.get("parameters", []):
                if parametro.get("in") in ("path", "query"):
                    encontrados.add((metodo.upper(), ruta, parametro["name"]))
    return encontrados


@pytest.fixture(scope="module")
def parametros():
    return _parametros_en_url()


def test_ninguna_url_nueva_lleva_datos_sensibles(parametros):
    sensibles = {p for p in parametros if SENSIBLES.match(_normalizar(p[2]))}
    nuevos = sorted(sensibles - PENDIENTES)
    assert not nuevos, (
        "Estos endpoints llevan datos sensibles en la URL; muévelos al cuerpo de un "
        "POST (p. ej. POST /<recurso>/busqueda):\n"
        + "\n".join(f"  {m} {r} · {n}" for m, r, n in nuevos)
    )


def test_pendientes_corregidos_se_quitan_de_la_lista(parametros):
    corregidos = sorted(PENDIENTES - parametros)
    assert not corregidos, (
        "Estos endpoints ya no llevan el dato en la URL: quítalos de PENDIENTES:\n"
        + "\n".join(f"  {m} {r} · {n}" for m, r, n in corregidos)
    )


@pytest.mark.parametrize(
    "nombre", ["numeroCuenta", "identificacion", "email", "fecha_nacimiento", "PIN"]
)
def test_detecta_los_nombres_sensibles(nombre):
    assert SENSIBLES.match(_normalizar(nombre))


@pytest.mark.parametrize("nombre", ["idCliente", "idCuenta", "clave", "q", "fecha"])
def test_no_marca_ids_ni_parametros_operativos(nombre):
    assert not SENSIBLES.match(_normalizar(nombre))
