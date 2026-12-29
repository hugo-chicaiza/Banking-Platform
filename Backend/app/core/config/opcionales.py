"""Módulos de desarrollo que el artefacto de producción no lleva."""

from importlib import import_module
from importlib.util import find_spec
from types import ModuleType


def si_viene(nombre: str) -> ModuleType | None:
    """El módulo, o None si el paquete desplegado no lo trae. Sus propios errores
    de importación no se ocultan."""
    return import_module(nombre) if find_spec(nombre) else None
