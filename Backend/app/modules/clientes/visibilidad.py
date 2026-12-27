"""Lo que cada usuario ve del cliente; ninguna respuesta lleva datos sensibles completos.

E5-05 (ASVS 8.2.3, 14.2.6, 15.3.1): documento, correo, teléfonos, fecha de nacimiento y
direcciones salen enmascarados del servidor para todos, también en el historial; el valor
completo solo se entrega por la revelación auditada con MFA (revelacion.py). El cajero ve
una ficha reducida, sin direcciones.
"""

import json
from collections.abc import Callable
from datetime import date
from typing import Any

from app.core.csv import enmascarar_documento
from app.core.security.auth import Usuario
from app.modules.clientes.schemas import (
    Cliente,
    ClienteHistorial,
    ClientePerfil,
    Direccion,
    PageCliente,
    PageClienteHistorial,
)
from app.modules.seguridad import funciones

ROLES_FICHA_COMPLETA = frozenset({"ASESOR", "SUPERVISOR", "ADMIN"})


def puede_consultar_ficha(usuario: Usuario, *, revelar: bool = False) -> bool:
    if not funciones.activa():
        return not revelar or ficha_completa(usuario)
    permisos = funciones.efectivos(usuario).funciones
    return {"clientes.consultar", "cuentas.consultar", "cuentas.verSaldo"}.issubset(
        permisos
    ) and (not revelar or "clientes.verSensible" in permisos)


def puede_ver_direcciones(usuario: Usuario) -> bool:
    if not ficha_completa(usuario):
        return False
    # Con el editor apagado se conserva el contrato de permisos anterior.
    if not funciones.activa():
        return True
    return "clientes.direcciones.consultar" in funciones.efectivos(usuario).funciones


def ficha_completa(usuario: Usuario) -> bool:
    return bool(ROLES_FICHA_COMPLETA & set(usuario.roles))


def enmascarar_email(valor: str | None) -> str | None:
    if not valor:
        return valor
    local, arroba, dominio = valor.partition("@")
    if not arroba:
        return enmascarar_documento(valor)
    return (local[:1] if len(local) > 1 else "") + "***@" + dominio


def enmascarar_telefono(valor: str | None) -> str | None:
    return valor if not valor else enmascarar_documento(valor)


def enmascarar_fecha(valor: date | str | None) -> str | None:
    """Solo el año: permite reconocer a la persona sin entregar la fecha."""
    if not valor:
        return None
    anio = str(valor)[:4]
    return f"**/**/{anio}" if anio.isdigit() else "**/**/****"


def enmascarar_texto(valor: str | None) -> str | None:
    return valor if not valor else "***"


def enmascarar_calle(valor: str) -> str:
    """Los tres primeros caracteres distinguen una dirección de otra al elegirla."""
    return valor[:3] + "***" if len(valor) > 6 else "***"


def enmascarar_direccion(direccion: Direccion) -> Direccion:
    """El código postal se muestra: cubre un área amplia y no ubica el domicilio."""
    return direccion.model_copy(
        update={
            "sector": enmascarar_texto(direccion.sector),
            "calle_direccion": enmascarar_calle(direccion.calle_direccion),
            "referencia_ubicacion": "***",
        }
    )


# Campo de ClientesHis (en minúsculas) -> cómo se muestran sus valores.
_MASCARAS_HISTORIAL: dict[str, Callable[[str], str | None]] = {
    "identificacion": enmascarar_documento,
    "fechanacimiento": enmascarar_fecha,
    "email": enmascarar_email,
    "email_secundario": enmascarar_email,
    "telefonocelular": enmascarar_telefono,
    "telefonoconvencional": enmascarar_telefono,
    "direccion.sector": enmascarar_texto,
    "direccion.calle_direccion": enmascarar_texto,
    "direccion.referencia_ubicacion": enmascarar_texto,
}


def _valor_historial(valor: Any, mascara: Callable[[str], str | None]) -> Any:
    # "None" es el texto que deja el historial de direcciones cuando no había valor.
    if valor is None or valor == "None":
        return valor
    return mascara(str(valor))


def enmascarar_historial(registro: ClienteHistorial) -> ClienteHistorial:
    mascara = _MASCARAS_HISTORIAL.get(registro.campo_modificado.lower())
    if mascara is None:
        return registro
    observaciones = registro.observaciones
    try:
        detalle = json.loads(observaciones)
    except ValueError:
        detalle = None  # Texto libre (motivo): no repite los valores.
    if isinstance(detalle, dict):
        for clave in ("valorAnterior", "valorNuevo"):
            if clave in detalle:
                detalle[clave] = _valor_historial(detalle[clave], mascara)
        observaciones = json.dumps(detalle, ensure_ascii=True, separators=(",", ":"))
    return registro.model_copy(
        update={
            "valor_anterior": _valor_historial(registro.valor_anterior, mascara),
            "valor_nuevo": _valor_historial(registro.valor_nuevo, mascara),
            "observaciones": observaciones,
        }
    )


def enmascarar_pagina_historial(pagina: PageClienteHistorial) -> PageClienteHistorial:
    return pagina.model_copy(
        update={"items": [enmascarar_historial(r) for r in pagina.items]}
    )


def enmascarar(cliente: Cliente, *, con_direcciones: bool) -> Cliente:
    return cliente.model_copy(
        update={
            "identificacion": enmascarar_documento(cliente.identificacion),
            "email": enmascarar_email(cliente.email),
            "telefono_celular": enmascarar_telefono(cliente.telefono_celular),
            "telefono_convencional": enmascarar_telefono(cliente.telefono_convencional),
            "fecha_nacimiento": None,
            "fecha_nacimiento_enmascarada": enmascarar_fecha(cliente.fecha_nacimiento),
            "direcciones": [enmascarar_direccion(d) for d in cliente.direcciones]
            if con_direcciones
            else [],
        }
    )


def aplicar_visibilidad[T: Cliente | ClientePerfil | PageCliente](
    datos: T, usuario: Usuario, *, permitido: bool | None = None
) -> T:
    if permitido is None:
        permitido = puede_ver_direcciones(usuario)
    if isinstance(datos, PageCliente):
        return datos.model_copy(
            update={
                "items": [enmascarar(c, con_direcciones=permitido) for c in datos.items]
            }
        )
    if isinstance(datos, ClientePerfil):
        return datos.model_copy(
            update={"cliente": enmascarar(datos.cliente, con_direcciones=permitido)}
        )
    return enmascarar(datos, con_direcciones=permitido)
