"""Petición mínima válida de cada ruta según su OpenAPI, para el barrido de fuga.

Solo campos obligatorios; todo identificador apunta al dato ajeno."""

import re
from datetime import date
from typing import Any

_UUID = "00000000-0000-4000-8000-000000000022"
# Candidatos para las cadenas con patrón: sirve el primero que lo cumpla
_CANDIDATAS = (
    "22", "022", "0022", "1710034065", "1790012345001", "001", "A22", "QA",
    "qa", "qa_22", "QA-22", "QA22", "0101", "010101", "12.34", "100.00",
    "2026-12-01", "2026-12", "2026", "123456", "1234", "qa@example.com",
    "0991234567", "USD", "EC", "es", "1.0", "08:00", _UUID, "42" * 32,
)  # fmt: skip


def normal(nombre: str) -> str:
    """`id_cliente`, `idCliente` e `IdCliente` son el mismo nombre."""
    return nombre.replace("_", "").lower()


def _ejemplo(
    s: dict[str, Any],
    defs: dict[str, Any],
    nombre: str,
    ajeno: int,
    valores: dict[str, Any],
) -> Any:
    if normal(nombre) in valores:
        return valores[normal(nombre)]
    if "$ref" in s:
        return _ejemplo(defs[s["$ref"].rsplit("/", 1)[1]], defs, nombre, ajeno, valores)
    if "allOf" in s:
        return _ejemplo(s["allOf"][0], defs, nombre, ajeno, valores)
    for clave in ("anyOf", "oneOf"):
        if clave in s:
            opciones = [o for o in s[clave] if o.get("type") != "null"]
            return _ejemplo(opciones[0], defs, nombre, ajeno, valores)
    if "const" in s:
        return s["const"]
    if "enum" in s:
        return s["enum"][0]
    tipo = s.get("type")
    if tipo == "object" or "properties" in s:
        obligatorias = s.get("required", [])
        return {
            k: _ejemplo(v, defs, k, ajeno, valores)
            for k, v in s.get("properties", {}).items()
            if k in obligatorias
        }
    if tipo == "array":
        cuantos = max(1, s.get("minItems", 1))
        elemento = _ejemplo(s.get("items", {}), defs, nombre, ajeno, valores)
        return [elemento] * cuantos
    if tipo == "boolean":
        return True
    if tipo in ("integer", "number"):
        minimo = s.get("minimum", s.get("exclusiveMinimum", 0) + 1)
        maximo = s.get("maximum", s.get("exclusiveMaximum"))
        if re.search(r"(?:^id)|(?:_id)|(?:Id)", nombre):
            return ajeno
        valor = max(minimo, 1)
        return valor if maximo is None else min(valor, maximo)
    formato = s.get("format")
    if formato == "date":
        return date(2026, 12, 1).isoformat()
    if formato == "date-time":
        return "2026-12-01T12:00:00"
    if formato == "uuid":
        return _UUID
    if formato == "email":
        return "qa@example.com"
    minimo, maximo = s.get("minLength", 1), s.get("maxLength", 10_000)
    patron = s.get("pattern")
    for valor in _CANDIDATAS if patron else ():
        if minimo <= len(valor) <= maximo and re.search(str(patron), valor):
            return valor
    if re.search(r"(?:^id)|(?:_id)|(?:Id)", nombre) and len(str(ajeno)) >= minimo:
        return str(ajeno)
    return ("QA" * (minimo + 1))[: max(minimo, min(maximo, 4))]


def peticion(
    spec: dict[str, Any],
    ruta: str,
    ajeno: int,
    valores: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """{'camino', 'json', 'params', 'headers'} de `MÉTODO /api/v1/...`."""
    metodo, camino = ruta.split(" ", 1)
    operacion = spec["paths"].get(camino, {}).get(metodo.lower(), {})
    defs = spec.get("components", {}).get("schemas", {})
    valores = valores or {}
    params: dict[str, Any] = {}
    cabeceras: dict[str, str] = {}
    for p in operacion.get("parameters", []):
        nombre, esquema = p["name"], p.get("schema", {})
        if p["in"] == "path":
            valor = _ejemplo(esquema, defs, nombre, ajeno, valores)
            if normal(nombre) in valores:
                pass
            elif esquema.get("type") == "string" and not (
                {"pattern", "enum", "format"} & esquema.keys()
            ):
                valor = str(ajeno)
            elif esquema.get("type") == "integer":
                valor = ajeno
            camino = camino.replace("{" + nombre + "}", str(valor))
        elif p.get("required"):
            destino = params if p["in"] == "query" else cabeceras
            if p["in"] in ("query", "header"):
                destino[nombre] = str(_ejemplo(esquema, defs, nombre, ajeno, valores))
    contenido = operacion.get("requestBody", {}).get("content", {})
    cuerpo = None
    if "application/json" in contenido:
        esquema = contenido["application/json"]["schema"]
        cuerpo = _ejemplo(esquema, defs, "", ajeno, valores)
    return {
        "camino": re.sub(r"\{[^}]+\}", str(ajeno), camino.removeprefix("/api/v1")),
        "json": cuerpo,
        "params": params,
        "headers": cabeceras,
    }
