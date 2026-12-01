"""E4-04 (#383): aprobación de asientos manuales en E0-08.

El envío deja el borrador en PENDIENTE_APROBACION y crea la solicitud
CON-ASIENTO-MANUAL; otra persona con con-asiento-aprobar la resuelve en /aprobaciones
(APROBADOR_ES_SOLICITANTE impide aprobar lo propio). La versión de la solicitud es la
huella de la cabecera y de las líneas del borrador: si algo cambia antes de aplicar,
E0-08 responde SOLICITUD_DESACTUALIZADA.

Un asiento PENDIENTE sin solicitud en curso (la aplicación falló, el rechazo no se pudo
aplicar o el envío no llegó a crearla) vuelve a BORRADOR la próxima vez que se edita,
se anula o se envía: no queda bloqueado para siempre.
"""

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import repository

CODIGO_ASIENTO = "CON-ASIENTO-MANUAL"
TIPO_OBJETIVO = "AsientoContable"
# Igual que Seguridad.TransaccionesInterfaz (migración seguridad 202611302010)
ROLES = frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
PERMISO_APROBACION = "con-asiento-aprobar"
TABLA = "Contabilidad.AsientoContable"


def objetivo_asiento(id_asiento: int, agencia: str) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_asiento), agencia)


def id_objetivo(objetivo: Objetivo) -> int:
    if (
        objetivo.tipo == TIPO_OBJETIVO
        and objetivo.id.isascii()
        and objetivo.id.isdecimal()
        and 0 < int(objetivo.id) <= 2147483647
    ):
        return int(objetivo.id)
    raise problema(422, "OBJETIVO_INVALIDO", "El asiento no es válido.")


def solicitud_en_curso(id_asiento: int, codigo: str = CODIGO_ASIENTO) -> bool:
    """¿Hay una solicitud Pendiente o Aprobada (EnCurso = 1) para el asiento?

    Si SeguridadDB no responde se asume que sí: el asiento no se libera a ciegas.
    """
    try:
        with get_engine("seguridad").connect() as seg:
            fila = seg.execute(
                text(
                    """
                    SELECT TOP (1) 1 FROM Seguridad.SolicitudAprobacion
                    WHERE CodigoTransaccion = :codigo AND TipoObjetivo = :tipo
                      AND IdObjetivo = :id AND EnCurso = 1
                    """
                ),
                {"codigo": codigo, "tipo": TIPO_OBJETIVO, "id": str(id_asiento)},
            ).scalar()
    except SQLAlchemyError:
        return True
    return fila is not None


def _desactualizada() -> Exception:
    return problema(
        409, "SOLICITUD_DESACTUALIZADA", "El objetivo cambio desde la solicitud."
    )


def _huella(cabecera: dict[str, Any], lineas: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(
            {"cabecera": cabecera, "lineas": lineas}, default=str, sort_keys=True
        ).encode()
    ).hexdigest()


def pendiente(
    conn: Connection, objetivo: Objetivo
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Cabecera y líneas del asiento PENDIENTE, bloqueados (applock y fila).

    El applock va primero, como en el motor: bóveda y el motor entran antes de
    bloquear numeración, asientos o cuentas.
    """
    id_asiento = id_objetivo(objetivo)
    repository.bloquear_contabilizacion(conn)
    actual = repository.bloquear_asiento(conn, id_asiento)
    if (
        actual is None
        or actual["origen"] != "MANUAL"
        or actual["estado"] != "PENDIENTE_APROBACION"
        or actual["id_agencia"] != objetivo.agencia
    ):
        raise _desactualizada()
    return actual, repository.lineas_borrador_manual(conn, id_asiento)


def _total(lineas: list[dict[str, Any]], lado: str) -> Decimal:
    return sum(
        (
            Decimal(linea["monto"])
            for linea in lineas
            if linea["tipo_movimiento"] == lado
        ),
        Decimal(0),
    )


class AprobacionAsientoManual:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        actual, lineas = pendiente(conn, objetivo)
        # Sin el concepto (texto libre): el detalle se consulta en CON-05
        return Plan(
            {"idAsientoContable": actual["id_asiento_contable"]},
            {
                "estado": "PENDIENTE_APROBACION",
                "numeroAsiento": actual["numero_asiento"],
            },
            {
                "estado": "CONTABILIZADO",
                "fechaAsiento": actual["fecha_asiento"].isoformat(),
                "idAgencia": actual["id_agencia"],
                "totalDebito": str(_total(lineas, "DEBITO")),
                "totalCredito": str(_total(lineas, "CREDITO")),
                "lineas": [
                    {
                        "codigoCuenta": linea["codigo_cuenta"],
                        "tipoMovimiento": linea["tipo_movimiento"],
                        "monto": str(linea["monto"]),
                    }
                    for linea in lineas
                ],
            },
            _huella(actual, lineas),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _huella(*pendiente(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("El asiento manual requiere un aprobador acreditado.")


OPERACION_ASIENTO_MANUAL = Operacion(
    CODIGO_ASIENTO,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    AprobacionAsientoManual(),
    tabla_auditada=TABLA,
    solicitud_directa=False,
)
