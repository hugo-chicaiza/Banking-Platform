"""Consulta simulada del estado de inscripción de un contribuyente."""

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import Field

from app.integrations.conectores.contrato import Conector
from app.integrations.conectores.proveedor import ConectorProveedor, Mensaje, Operacion
from app.integrations.conectores.simulador import Caso, TransporteSimulado

Ruc = Annotated[str, Field(pattern=r"^[0-9]{13}$", repr=False)]


class ConsultaContribuyente(Mensaje):
    ruc: Ruc


class EstadoContribuyente(Mensaje):
    ruc: Ruc
    estado_inscripcion: Literal["ACTIVO", "SUSPENDIDO", "CANCELADO"]


SRI_CONTRIBUYENTE: Operacion[ConsultaContribuyente, EstadoContribuyente] = Operacion(
    codigo="SRI_CONTRIBUYENTE",
    codificar=lambda consulta: {"ruc": consulta.ruc},
    respuesta=EstadoContribuyente,
    corresponde=lambda consulta, datos: consulta.ruc == datos.ruc,
)


def contribuyente_simulado(
    caso: Callable[[], Caso] | None = None,
) -> Conector[ConsultaContribuyente, EstadoContribuyente]:
    transporte = TransporteSimulado(
        exito=lambda consulta: {"ruc": consulta["ruc"], "estado_inscripcion": "ACTIVO"},
        rechazo=(
            "CONTRIBUYENTE_NO_ENCONTRADO",
            "El registro simulado no encontró el RUC.",
        ),
        caso=caso if caso is not None else lambda: Caso.EXITO,
    )
    return ConectorProveedor(SRI_CONTRIBUYENTE, transporte)
