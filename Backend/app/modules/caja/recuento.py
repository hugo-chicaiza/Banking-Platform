"""Vigencia del conteo del cuadre e invalidación cuando cambia el efectivo.

Todas las funciones se llaman con la jornada y el cuadre bloqueados: ese bloqueo
serializa el borrador, el conteo, las dotaciones, la autorización y el cierre.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.caja import inventario
from app.modules.caja import repository as repo
from app.modules.caja.repository import Fila
from app.modules.contabilidad import repository as contable
from app.modules.contabilidad.asientos import reversar

_TOTALES = (
    "SaldoInicial",
    "TotalDotaciones",
    "TotalDepositos",
    "TotalRetiros",
    "TotalPagos",
    "TotalDevolucionesBoveda",
)


def vigente(totales: Mapping[str, Any], cuadre: Mapping[str, Any]) -> bool:
    """Compara cada total: dos movimientos pueden compensarse en el saldo neto.

    La devolución final es posterior al conteo y no lo desactualiza.
    """
    actuales = {
        **totales,
        "TotalDevolucionesBoveda": totales["TotalDevolucionesBoveda"]
        - totales.get("TotalDevolucionFinal", 0),
    }
    return all(actuales[total] == cuadre[total] for total in _TOTALES)


def exigir_sin_devolucion_final(
    conn: Connection, id_jornada: int, totales: Mapping[str, Any]
) -> None:
    """El conteo queda comprometido por la devolución final, hecha o solicitada."""
    if totales.get("TotalDevolucionFinal", 0):
        raise problema(409, "CUADRE_YA_DEVUELTO", "El efectivo contado ya se devolvió.")
    if repo.devolucion_final_pendiente(conn, id_jornada):
        raise problema(
            409,
            "DEVOLUCIONES_PENDIENTES",
            "Cancele la solicitud de devolución final antes de volver a contar.",
        )


def asiento_diferencia(conn: Connection, id_cuadre: int) -> tuple[str, int | None]:
    """Clave del asiento de diferencia en uso y su id, o la siguiente clave libre.

    Un asiento reversado conserva su clave: la autorización siguiente necesita otra.
    """
    contable.bloquear_contabilizacion(conn)
    base = f"DIFERENCIA_CUADRE_CAJA:{id_cuadre}"
    clave, version = base, 1
    while (asiento := contable.buscar_asiento_evento(conn, clave)) is not None:
        if asiento["Estado"] != "REVERSADO":
            return clave, int(asiento["IdAsientoContable"])
        version += 1
        clave = f"{base}:{version}"
    return clave, None


def invalidar(
    conn: Connection, id_jornada: int, cuadre: Fila, actor: int, motivo: str
) -> dict[str, Any]:
    """Anula el conteo y su autorización, y devuelve la evidencia para la auditoría."""
    id_cuadre = cuadre["IdCuadreCaja"]
    trazada = inventario.existe(conn, id_jornada)
    evidencia: dict[str, Any] = {
        "idCuadreCaja": id_cuadre,
        "conteo": str(cuadre["SaldoFinalFisico"]),
        "diferencia": str(cuadre["DiferenciaDinero"]),
        "idAutorizadoPor": cuadre["IdAutorizadoPor"],
        "motivo": motivo,
    }
    if trazada:
        evidencia["piezas"] = inventario.conteo_confirmado(conn, id_jornada)
        inventario.anular_conteo(conn, id_jornada)
    if cuadre["IdAutorizadoPor"] is not None and cuadre["DiferenciaDinero"]:
        _, id_asiento = asiento_diferencia(conn, id_cuadre)
        if id_asiento is not None:
            evidencia["idAsientoReversado"] = id_asiento
            evidencia["idAsientoReversion"] = reversar(
                conn, id_asiento, motivo, actor=actor
            )
    repo.invalidar_conteo(conn, id_cuadre)
    return evidencia
